import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from pricepilot.optimization import Objective, PricingPolicy, optimize_prices
from pricepilot.optimization.demand_response import draw_parameters, expected_units
from pricepilot.optimization.economics import net_price_for_margin, unit_contribution
from pricepilot.optimization.engine import pass_through_prices, price_bounds, to_price_points
from pricepilot.optimization.inputs import available_supply, data_quality_flags, demand_error_for
from pricepilot.optimization.portfolio import InfeasiblePortfolioError, select_portfolio

FREE = PricingPolicy(
    max_increase=0.5,
    max_decrease=0.5,
    max_premium_to_competitors=None,
    max_discount_to_competitors=None,
    price_support_margin=0.5,
    round_to_price_points=False,
    risk_aversion=0,
    min_portfolio_volume=None,
    repricing_cost=0,
    min_gain_dollars=0,
)
# Not applicable to a price that stays, so these may be empty.
OPTIONAL = ["breakeven_elasticity"]


def test_recovers_the_textbook_optimum(optimizer_inputs) -> None:
    """With constant elasticity the best price is cost * e / (1 + e)."""
    certain = optimizer_inputs.assign(std_error=1e-6, demand_error=0.0)
    out = optimize_prices(certain, FREE, n_draws=2, n_candidates=1001)
    np.testing.assert_allclose(out["recommended_price"], [120, 80, 100, 12], rtol=0.003)
    assert out["action"].tolist() == ["increase", "decrease", "maintain", "increase"]


def test_reported_impact_is_the_profit_formula(optimizer_inputs) -> None:
    certain = optimizer_inputs.assign(std_error=1e-9, demand_error=0.0)
    row = optimize_prices(certain, FREE, n_draws=2).iloc[0]
    units = 100 * (row["recommended_price"] / 100) ** -2.0
    profit = (row["recommended_price"] - 60) * units
    assert row["projected_demand"] == pytest.approx(units)
    assert row["profit_impact"] == pytest.approx(profit - 40 * 100)
    assert row["revenue_impact"] == pytest.approx(row["recommended_price"] * units - 10_000)


def test_change_limits_hold(optimizer_inputs) -> None:
    out = optimize_prices(optimizer_inputs, PricingPolicy(min_portfolio_volume=None))
    assert out["price_change_pct"].between(-0.1001, 0.1001).all()
    assert out.loc[0, "binding_constraints"] == ["maximum increase"]
    assert out.loc[1, "binding_constraints"] == ["maximum decrease"]


def test_competitor_band_limits_increases(optimizer_inputs) -> None:
    policy = PricingPolicy(max_premium_to_competitors=0.03, min_portfolio_volume=None)
    out = optimize_prices(optimizer_inputs, policy)
    assert out.loc[0, "recommended_price"] <= 103.01


def test_price_far_above_the_band_is_not_forced_to_jump(optimizer_inputs) -> None:
    expensive = optimizer_inputs.assign(
        competitor_avg_price=optimizer_inputs["current_price"] * 0.5
    )
    out = optimize_prices(expensive, PricingPolicy(min_portfolio_volume=None))
    assert (out["recommended_price"] <= out["current_price"]).all()
    assert (out["price_change_pct"] >= -0.1001).all()


def test_never_leaves_the_observed_price_range(optimizer_inputs) -> None:
    narrow = optimizer_inputs.assign(max_observed_price=optimizer_inputs["current_price"])
    policy = PricingPolicy(price_support_margin=0.02, min_portfolio_volume=None)
    out = optimize_prices(narrow, policy)
    assert (out["recommended_price"] <= out["current_price"] * 1.02 + 0.01).all()


def test_product_specific_floor_and_ceiling(optimizer_inputs) -> None:
    limited = optimizer_inputs.assign(
        price_ceiling=[104.0, np.nan, np.nan, np.nan], price_floor=[np.nan, 97.0, np.nan, np.nan]
    )
    out = optimize_prices(limited, PricingPolicy(min_portfolio_volume=None))
    assert out.loc[0, "recommended_price"] <= 104.0
    assert out.loc[1, "recommended_price"] >= 97.0


def test_negative_margin_product_escalates_when_floor_is_unreachable(optimizer_inputs) -> None:
    losing = optimizer_inputs.assign(unit_cost=[130.0, 55.0, 55.0, 5.5])
    row = optimize_prices(losing, PricingPolicy()).iloc[0]
    assert row["current_margin_pct"] < 0
    assert row["action"] == "manual_review"
    assert "constraints conflict" in row["rationale"]
    # The reviewer sees the largest step the change limit allows, never an empty suggestion.
    assert row["current_price"] * 1.08 < row["recommended_price"] <= row["current_price"] * 1.10
    assert row["binding_constraints"] == ["maximum increase"]
    assert "Raising price" in row["rationale"]


def test_a_step_that_still_loses_money_says_so(optimizer_inputs) -> None:
    losing = optimizer_inputs.assign(unit_cost=[190.0, 55.0, 55.0, 5.5])
    row = optimize_prices(losing, PricingPolicy()).iloc[0]
    assert row["projected_margin_pct"] < 0
    assert row["recommended_price"] > row["current_price"]
    assert "still loses money" in row["failure_conditions"]
    assert np.isnan(row["breakeven_elasticity"])


def test_a_conflict_without_a_useful_step_says_so(optimizer_inputs) -> None:
    """Today's price already sits at the ceiling, and that is below what the margin needs."""
    stuck = optimizer_inputs.assign(
        unit_cost=[130.0, 55.0, 55.0, 5.5],
        price_ceiling=[optimizer_inputs["current_price"].iloc[0], np.nan, np.nan, np.nan],
    )
    row = optimize_prices(stuck, PricingPolicy()).iloc[0]
    assert row["action"] == "manual_review"
    assert row["recommended_price"] == row["current_price"]
    assert "No permitted price change would help" in row["rationale"]


def test_a_price_far_above_its_ceiling_is_stepped_down(optimizer_inputs) -> None:
    ceiling = optimizer_inputs["current_price"].iloc[0] * 0.7
    out = optimize_prices(
        optimizer_inputs.assign(price_ceiling=[ceiling, np.nan, np.nan, np.nan]), PricingPolicy()
    )
    row = out.iloc[0]
    assert row["action"] == "manual_review"
    assert row["current_price"] * 0.9 <= row["recommended_price"] < row["current_price"]


def test_suggestions_for_conflicts_do_not_change_other_prices(optimizer_inputs) -> None:
    """A suggestion is for the reviewer only. It must not use up the shared volume limit."""
    losing = optimizer_inputs.assign(unit_cost=[130.0, 55.0, 55.0, 5.5])
    blocked = losing.assign(price_ceiling=[losing["current_price"].iloc[0], *[np.nan] * 3])
    with_step, without = (optimize_prices(x, PricingPolicy()) for x in (losing, blocked))
    assert with_step["recommended_price"][0] != without["recommended_price"][0]
    assert with_step["recommended_price"][1:].equals(without["recommended_price"][1:])


def test_confidence_of_a_held_price_is_the_quality_of_its_evidence(optimizer_inputs) -> None:
    out = optimize_prices(optimizer_inputs, PricingPolicy(max_price_changes=0))
    held = out["action"] == "maintain"
    assert held.any()
    assert (out["confidence"][held] == optimizer_inputs["reliability"][held]).all()


def test_margin_floor_forces_a_reachable_increase(optimizer_inputs) -> None:
    thin = optimizer_inputs.assign(unit_cost=[92.0, 55.0, 55.0, 5.5], elasticity=-30.0)
    policy = PricingPolicy(min_portfolio_volume=None)
    row = optimize_prices(thin, policy).iloc[0]
    assert row["projected_margin_pct"] >= policy.min_contribution_margin - 0.001


def test_unreliable_elasticity_goes_to_manual_review(optimizer_inputs) -> None:
    out = optimize_prices(optimizer_inputs.assign(reliability="low"), PricingPolicy())
    assert out.loc[0, "action"] == "manual_review"
    assert out.loc[0, "confidence"] == "low"
    assert out.loc[0, "status"] == "pending"


def test_wide_uncertainty_goes_to_manual_review(optimizer_inputs) -> None:
    vague = optimizer_inputs.assign(std_error=1.6, elasticity=-2.6)
    out = optimize_prices(vague, PricingPolicy(risk_aversion=0, min_portfolio_volume=None))
    moved = out["price_change_pct"].abs() > 0
    assert set(out.loc[moved, "action"]) <= {"manual_review"}


def test_data_quality_flag_goes_to_manual_review(optimizer_inputs) -> None:
    flagged = optimizer_inputs.assign(data_quality_flag=["competitor prices are stale", "", "", ""])
    out = optimize_prices(flagged, PricingPolicy(min_portfolio_volume=None))
    assert out.loc[0, "action"] == "manual_review"
    assert "stale" in out.loc[0, "rationale"]
    assert out.loc[1, "action"] == "decrease"


def test_zero_demand_is_held(optimizer_inputs) -> None:
    out = optimize_prices(optimizer_inputs.assign(base_units=0.0), PricingPolicy())
    assert (out["action"] == "maintain").all()
    assert np.isfinite(out.drop(columns=OPTIONAL).select_dtypes("number")).all().all()


def test_scarce_stock_removes_the_case_for_a_price_cut(optimizer_inputs) -> None:
    scarce = optimizer_inputs.assign(available_units=60.0)
    out = optimize_prices(scarce, PricingPolicy(min_portfolio_volume=None))
    assert out.loc[1, "action"] != "decrease"
    assert (out["projected_demand"] <= 60.0 + 1e-9).all()


def test_missing_competitor_price_is_survivable(optimizer_inputs) -> None:
    out = optimize_prices(optimizer_inputs.assign(competitor_avg_price=np.nan), PricingPolicy())
    assert "No current competitor price" in out.loc[0, "rationale"]


def test_extreme_values_stay_finite(optimizer_inputs) -> None:
    extreme = optimizer_inputs.assign(
        elasticity=[-0.01, -25.0, -2.0, -2.0], base_units=[1e7, 1e7, 1e-3, 0]
    )
    out = optimize_prices(extreme, PricingPolicy(min_portfolio_volume=None))
    assert np.isfinite(out.drop(columns=OPTIONAL).select_dtypes("number")).all().all()


@pytest.mark.parametrize("objective", list(Objective))
def test_objectives_respect_their_profit_floor(optimizer_inputs, objective) -> None:
    policy = PricingPolicy(objective=objective, min_portfolio_volume=None)
    out = optimize_prices(optimizer_inputs, policy)
    limit = 0.0 if objective is Objective.PROFIT else policy.profit_tolerance
    assert (out["profit_impact"] >= -limit * out["current_profit"] - 1e-6).all()


def test_volume_objective_sells_more_than_profit_objective(optimizer_inputs) -> None:
    def units(objective):
        policy = PricingPolicy(objective=objective, min_portfolio_volume=None)
        return optimize_prices(optimizer_inputs, policy)["projected_demand"].sum()

    assert units(Objective.VOLUME) > units(Objective.PROFIT)
    assert units(Objective.REVENUE) >= units(Objective.PROFIT)


def test_portfolio_volume_floor(optimizer_inputs) -> None:
    free = optimize_prices(optimizer_inputs, PricingPolicy(min_portfolio_volume=None))
    held = optimize_prices(optimizer_inputs, PricingPolicy(min_portfolio_volume=1.0))
    assert held["projected_demand"].sum() >= held["current_demand"].sum() * 0.999
    assert held["profit_impact"].sum() <= free["profit_impact"].sum() + 1e-6


def test_volume_floor_holds_for_the_changes_actually_proposed(rng) -> None:
    """Regression: an evidence check once cancelled the cuts that kept volume above the floor."""
    n = 300
    price = rng.uniform(20, 300, n)
    products = pd.DataFrame(
        {
            "product_id": np.arange(n),
            "current_price": price,
            "unit_cost": price * rng.uniform(0.5, 0.75, n),
            "variable_cost": price * 0.04,
            "price_realization": 0.95,
            "competitor_avg_price": price * rng.uniform(0.95, 1.2, n),
            "elasticity": rng.uniform(-3.5, -1.3, n),
            "std_error": rng.uniform(0.2, 0.8, n),
            "reliability": rng.choice(["high", "medium", "low"], n, p=[0.4, 0.45, 0.15]),
            "base_units": rng.uniform(5, 200, n),
            "available_units": 1e6,
            "demand_error": 0.2,
            "min_observed_price": price * 0.85,
            "max_observed_price": price * 1.1,
        }
    )
    out = optimize_prices(products, PricingPolicy(min_portfolio_volume=0.97))
    proposed = out[out["action"].isin(["increase", "decrease"])]
    lost = (proposed["current_demand"] - proposed["projected_demand"]) * proposed["current_price"]
    total = (out["current_demand"] * out["current_price"]).sum()
    assert len(proposed) > 20
    assert lost.sum() <= 0.03 * total + 1e-6
    assert (proposed["profit_impact"] > 0).all()
    assert (proposed["probability_of_gain"] >= 0.70).all()


def test_volume_floor_weighs_products_by_value(optimizer_inputs) -> None:
    """Regression: a floor in pieces made a $7 filter weigh as much as a $340 tire."""
    pair = optimizer_inputs.iloc[[0, 0]].assign(product_id=[1, 2]).reset_index(drop=True)
    money = ["current_price", "unit_cost", "variable_cost", "competitor_avg_price",
             "min_observed_price", "max_observed_price"]  # fmt: skip
    pair.loc[0, money] = pair.loc[0, money] / 20
    policy = PricingPolicy(
        min_portfolio_volume=0.97, round_to_price_points=False, repricing_cost=0,
        min_gain_dollars=0,
    )  # fmt: skip
    out = optimize_prices(pair, policy)
    # Same demand and margins, so the cheap product must not be the only one held back.
    assert out.loc[0, "price_change_pct"] == pytest.approx(out.loc[1, "price_change_pct"], abs=0.02)


def test_a_hold_caused_by_the_volume_floor_says_so(optimizer_inputs) -> None:
    """Regression: such holds once claimed that no change offered a gain."""
    raises = optimizer_inputs.assign(elasticity=-1.6, unit_cost=optimizer_inputs["unit_cost"] / 1.1)
    free = optimize_prices(raises, PricingPolicy(min_portfolio_volume=None))
    held = optimize_prices(raises, PricingPolicy(min_portfolio_volume=0.99))
    affected = held["price_change_pct"] != free["price_change_pct"]
    assert affected.any()
    for row in held[affected].itertuples():
        assert "portfolio volume floor" in row.binding_constraints
        if row.action == "maintain":
            assert "total sales volume" in row.rationale


def test_unit_contribution_counts_returns_and_fees() -> None:
    products = pd.DataFrame(
        {"unit_cost": [60.0], "variable_cost": [5.0], "return_rate": [0.1], "fee_rate": [0.03]}
    )
    # Per 100 sold at $100: 90 kept. Revenue 9,000, goods 5,400, freight 110 x 5, fee 300.
    expected = (9_000 - 5_400 - 550 - 300) / 100
    assert unit_contribution(products, np.array([100.0]))[0] == pytest.approx(expected)
    lowest = net_price_for_margin(products, 0.08)
    assert unit_contribution(products, lowest)[0] / lowest[0] == pytest.approx(0.08)


def test_small_gains_are_not_worth_a_price_change(optimizer_inputs) -> None:
    tiny = optimizer_inputs.assign(base_units=0.5)
    out = optimize_prices(tiny, PricingPolicy(min_portfolio_volume=None))
    assert (out["action"] == "maintain").all()


def pass_through_case(inputs: pd.DataFrame, **changes) -> pd.DataFrame:
    """Supplier costs rose by 5% since the last price change; elasticity is not reliable."""
    return inputs.assign(
        cost_at_last_price=inputs["unit_cost"] / 1.05, reliability="low", **changes
    )


def test_uncertain_products_pass_a_cost_increase_on(optimizer_inputs) -> None:
    case = pass_through_case(optimizer_inputs)
    out = optimize_prices(case, PricingPolicy(min_portfolio_volume=None))
    passed = out[out["basis"] == "cost pass-through"]
    assert len(passed)
    assert (passed["action"] == "increase").all()
    rise = passed["recommended_price"] - passed["current_price"]
    allowed = case["unit_cost"] - case["cost_at_last_price"]
    assert (rise <= allowed.loc[passed.index] + 1e-9).all()
    assert passed["rationale"].str.startswith("Passes the latest supplier increase on").all()


def test_pass_through_adds_only_the_part_still_missing(optimizer_inputs) -> None:
    """Regression: an earlier partial price increase used to hide the rest of a cost increase."""
    one = optimizer_inputs.iloc[[0]].assign(
        current_price=104.0, unit_cost=66.0, usual_cost=60.0, cost_at_last_price=66.0,
        reference_price=110.0,
    )  # fmt: skip
    policy = PricingPolicy(round_to_price_points=False)
    price = pass_through_prices(one, price_bounds(one, policy), policy)
    # At $104 the usual 40% margin covers a cost of $62.40, so $3.60 of the increase is missing.
    assert price[0] == pytest.approx(107.60)


def test_bad_data_or_a_small_cost_move_is_not_passed_on(optimizer_inputs) -> None:
    policy = PricingPolicy(min_portfolio_volume=None)
    flagged = pass_through_case(optimizer_inputs, data_quality_flag="almost no recent sales")
    assert (optimize_prices(flagged, policy)["basis"] == "optimized").all()
    small = pass_through_case(optimizer_inputs).assign(
        cost_at_last_price=optimizer_inputs["unit_cost"] / 1.02
    )
    assert (optimize_prices(small, policy)["basis"] == "optimized").all()
    off = PricingPolicy(min_portfolio_volume=None, pass_through_trigger=None)
    assert (optimize_prices(pass_through_case(optimizer_inputs), off)["basis"] == "optimized").all()


def test_breakeven_elasticity_marks_the_turning_point(optimizer_inputs) -> None:
    out = optimize_prices(optimizer_inputs, FREE)
    row = out[out["action"].isin(["increase", "decrease"])].iloc[0]
    source = optimizer_inputs.loc[row.name]
    cost = source["unit_cost"] + source["variable_cost"]
    net = source["price_realization"]
    before = row["current_price"] * net - cost
    ratio = row["recommended_price"] / row["current_price"]
    after = (row["recommended_price"] * net - cost) * ratio ** row["breakeven_elasticity"]
    assert after == pytest.approx(before)
    assert f"{row['breakeven_elasticity']:.1f}" in row["failure_conditions"]


def test_every_new_price_is_a_regular_price_point(optimizer_inputs) -> None:
    out = optimize_prices(optimizer_inputs, PricingPolicy(min_portfolio_volume=None))
    changed = out[out["action"].isin(["increase", "decrease"])]
    cents = (changed["recommended_price"] * 100).round().astype(int) % 100
    assert cents.isin([99, 49]).all()


def test_unknown_stock_and_no_rivals_do_not_block_pricing(optimizer_inputs) -> None:
    unknown = optimizer_inputs.assign(available_units=np.nan, competitor_avg_price=np.nan)
    out = optimize_prices(unknown, PricingPolicy(min_portfolio_volume=None))
    assert out["action"].isin(["increase", "decrease"]).any()


def test_volume_floor_can_be_anchored_to_a_reference_price(optimizer_inputs) -> None:
    """After an earlier increase, the anchored floor must win back volume."""
    raised = optimizer_inputs.assign(reference_price=optimizer_inputs["current_price"] / 1.1)
    out = optimize_prices(raised, PricingPolicy(min_portfolio_volume=0.97))
    assert out["projected_demand"].sum() > out["current_demand"].sum()


def test_change_budget_picks_the_most_valuable_changes(optimizer_inputs) -> None:
    policy = PricingPolicy(max_price_changes=1, min_portfolio_volume=None)
    out = optimize_prices(optimizer_inputs, policy)
    free = optimize_prices(optimizer_inputs, PricingPolicy(min_portfolio_volume=None))
    assert (out["price_change_pct"] != 0).sum() == 1
    assert out["profit_impact"].max() == pytest.approx(free["profit_impact"].max())


def test_portfolio_solver_reports_infeasibility() -> None:
    gain, units = np.zeros((2, 2)), np.ones((2, 2))
    allowed = np.ones((2, 2), dtype=bool)
    for max_changes in (None, 1):
        with pytest.raises(InfeasiblePortfolioError):
            select_portfolio(gain, units, allowed, max_changes, min_units=5)


def test_integer_program_matches_brute_force(rng) -> None:
    gain = np.column_stack([np.zeros(5), rng.uniform(0, 10, (5, 3))])
    units = rng.uniform(1, 10, (5, 4))
    allowed = np.ones((5, 4), dtype=bool)
    choice = select_portfolio(gain, units, allowed, max_changes=2, min_units=20)
    rows = np.arange(5)
    best = max(
        gain[rows, list(c)].sum()
        for c in np.ndindex(*(4,) * 5)
        if np.count_nonzero(c) <= 2 and units[rows, list(c)].sum() >= 20
    )
    assert gain[rows, choice].sum() == pytest.approx(best, rel=1e-3)


def test_input_validation(optimizer_inputs) -> None:
    with pytest.raises(ValueError, match="missing columns"):
        optimize_prices(optimizer_inputs.drop(columns="elasticity"))
    with pytest.raises(ValueError, match="positive"):
        optimize_prices(optimizer_inputs.assign(current_price=0.0))
    with pytest.raises(ValidationError):
        PricingPolicy(max_increase=5)
    with pytest.raises(ValidationError):
        PricingPolicy(typo=1)
    assert optimize_prices(optimizer_inputs.iloc[:0]).empty


def test_same_seed_same_answer(optimizer_inputs) -> None:
    pd.testing.assert_frame_equal(
        optimize_prices(optimizer_inputs, seed=3), optimize_prices(optimizer_inputs, seed=3)
    )


def test_price_points() -> None:
    np.testing.assert_allclose(
        to_price_points(np.array([7.60, 7.30, 45.2, 0.1])), [7.49, 7.49, 44.99, 0.49]
    )


def test_draws_are_centred_and_never_upward_sloping() -> None:
    slopes, level = draw_parameters(
        np.array([-2.0, -0.1]), np.array([0.3, 1.0]), np.array([0.2, 0.2]), 4000, 0
    )
    assert slopes[0].mean() == pytest.approx(-2.0, abs=0.02)
    assert level.mean() == pytest.approx(1.0, abs=0.02)
    assert (slopes < 0).all()
    assert expected_units(np.array(100.0), np.array(1.0), np.array(-2.0)) == 100.0


def test_input_helpers() -> None:
    supply = available_supply(pd.Series([10]), pd.Series([20]), pd.Series([8]), 4)
    assert supply.iat[0] == 20
    errors = demand_error_for(pd.Series([5, 20, 500]), {"low": 0.5, "mid": 0.3, "high": 0.1})
    np.testing.assert_allclose(errors, [0.5, 0.3, 0.1])
    as_of = pd.Timestamp("2026-11-30")
    snapshot = pd.DataFrame(
        {
            "competitor_last_seen": ["2026-11-23", "2026-10-01", None, "2026-11-23"],
            "competitor_count": [4, 4, 0, 4],
            "units_13w": [100, 100, 100, 1],
        }
    )
    assert data_quality_flags(snapshot, as_of).tolist() == [
        "",
        "competitor prices are stale",
        "too few competitor prices",
        "almost no recent sales",
    ]
    no_rivals = snapshot.assign(competitor_count=0, competitor_last_seen=None)
    assert data_quality_flags(no_rivals, as_of).tolist() == ["", "", "", "almost no recent sales"]


def cost_shock(inputs: pd.DataFrame, factor: float = 1.10) -> pd.DataFrame:
    """Costs jump; the reference price is the one that restores the old margin."""
    return inputs.assign(
        unit_cost=inputs["unit_cost"] * factor,
        reference_price=inputs["current_price"] * factor,
        max_observed_price=inputs["current_price"],
        competitor_avg_price=inputs["current_price"] / 1.2,
    )


def test_a_cost_increase_can_be_passed_on(optimizer_inputs) -> None:
    """Regression: last year's prices, rivals and the volume floor once blocked pass-through."""
    shocked = cost_shock(optimizer_inputs)
    policy = PricingPolicy(price_support_margin=0.0, min_probability_of_gain=0.5)
    blocked = price_bounds(shocked.drop(columns="reference_price"), policy)
    free = price_bounds(shocked, policy)
    assert (blocked.high < shocked["reference_price"] * 0.95).all()
    assert (free.high >= shocked["reference_price"] - 1e-9).all()
    current = shocked["current_price"].to_numpy()
    assert (free.high <= current * (1 + policy.max_increase) + 1e-9).all()


def test_restoring_the_margin_never_overrides_a_product_ceiling(optimizer_inputs) -> None:
    ceiling = optimizer_inputs["current_price"] * 1.02
    bounds = price_bounds(
        cost_shock(optimizer_inputs).assign(price_ceiling=ceiling), PricingPolicy()
    )
    assert (bounds.high <= ceiling + 1e-9).all()


def test_uncertainty_makes_changes_less_attractive(optimizer_inputs) -> None:
    """The risk penalty lowers the score of uncertain moves, it never rewards them."""
    unsure = optimizer_inputs.assign(std_error=0.4, demand_error=0.1)
    free = FREE.model_copy(update={"min_probability_of_gain": 0.5})
    bold = optimize_prices(unsure, free)
    careful = optimize_prices(unsure, free.model_copy(update={"risk_aversion": 1.0}))
    moved = bold["action"].isin(["increase", "decrease"])
    assert moved.any()
    assert (
        careful.loc[moved, "price_change_pct"].abs() <= bold.loc[moved, "price_change_pct"].abs()
    ).all()
    assert careful["price_change_pct"].abs().sum() < bold["price_change_pct"].abs().sum()
