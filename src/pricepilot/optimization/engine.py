"""Price optimization engine.

For every product: build candidate prices inside the guardrails, simulate profit at each one
over many draws of elasticity and demand, choose the best risk-adjusted candidate, then decide
whether the evidence is strong enough to recommend it. Nothing here changes a real price.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from pricepilot.optimization.demand_response import draw_parameters, expected_units
from pricepilot.optimization.explanations import (
    PriceBounds,
    binding_constraints,
    confidence_label,
    rationale,
    risk_label,
)
from pricepilot.optimization.policy import Objective, PricingPolicy
from pricepilot.optimization.portfolio import InfeasiblePortfolioError, select_portfolio

REQUIRED_COLUMNS = (
    "product_id",
    "current_price",
    "unit_cost",
    "variable_cost",
    "price_realization",
    "competitor_avg_price",
    "base_units",
    "available_units",
    "elasticity",
    "std_error",
    "reliability",
    "demand_error",
    "min_observed_price",
    "max_observed_price",
)
CANDIDATES_PER_PRODUCT = 41
ENGINE_VERSION = 3  # raise when the logic changes, so stored batches are not reused
TARGET_WEEKS_OF_SUPPLY = 13
EXCESS_STOCK_CHARGE = 0.10  # value lost per unit of excess stock carried, as a share of cost
MATERIAL_MOVE = 0.01


def to_price_points(price: np.ndarray) -> np.ndarray:
    """Round to .99 endings (.49 also allowed below $20)."""
    price = np.asarray(price, dtype=float)
    fine = np.round(price * 2) / 2 - 0.01
    whole = np.round(price) - 0.01
    return np.maximum(np.where(price < 20, fine, whole), 0.49)


def price_bounds(products: pd.DataFrame, policy: PricingPolicy) -> PriceBounds:
    """Intersect every product-level constraint into one interval."""
    current = products["current_price"].to_numpy(dtype=float)
    competitor = products["competitor_avg_price"].to_numpy(dtype=float)
    unit_total = (products["unit_cost"] + products["variable_cost"]).to_numpy(dtype=float)
    realization = products["price_realization"].to_numpy(dtype=float)
    nothing = np.full(len(products), np.nan)

    def optional(column: str) -> np.ndarray:
        return products[column].to_numpy(dtype=float) if column in products else nothing

    floors = {
        "minimum margin": unit_total / (realization * (1 - policy.min_contribution_margin)),
        "maximum decrease": current * (1 - policy.max_decrease),
        "observed price range": products["min_observed_price"].to_numpy(dtype=float)
        * (1 - policy.price_support_margin),
        "product price floor": optional("price_floor"),
    }
    ceilings = {
        "maximum increase": current * (1 + policy.max_increase),
        "observed price range": products["max_observed_price"].to_numpy(dtype=float)
        * (1 + policy.price_support_margin),
        "product price ceiling": optional("price_ceiling"),
    }
    if policy.max_discount_to_competitors is not None:
        floors["competitor discount limit"] = competitor * (1 - policy.max_discount_to_competitors)
    if policy.max_premium_to_competitors is not None:
        ceilings["competitor premium limit"] = competitor * (1 + policy.max_premium_to_competitors)

    # Passing cost through is not an experiment: past prices and rivals may never keep a product
    # below the price that restores its usual margin. The change limit still applies.
    usual = np.nan_to_num(optional("reference_price"), nan=-np.inf)
    for rule in ("observed price range", "competitor premium limit"):
        if rule in ceilings:
            ceilings[rule] = np.maximum(ceilings[rule], usual)

    # The competitor band is a target, not a wall: a product already outside it may stay put or
    # move towards it, but is never forced to jump further than the change limits allow.
    if "competitor discount limit" in floors:
        floors["competitor discount limit"] = np.minimum(
            floors["competitor discount limit"], current
        )
    if "competitor premium limit" in ceilings:
        ceilings["competitor premium limit"] = np.maximum(
            ceilings["competitor premium limit"], current
        )
    low_stack = np.nan_to_num(np.stack(list(floors.values())), nan=-np.inf)
    high_stack = np.nan_to_num(np.stack(list(ceilings.values())), nan=np.inf)
    return PriceBounds(
        low=low_stack.max(axis=0),
        high=high_stack.min(axis=0),
        low_rule=np.array(list(floors))[low_stack.argmax(axis=0)],
        high_rule=np.array(list(ceilings))[high_stack.argmin(axis=0)],
    )


def _candidate_prices(
    current: np.ndarray, bounds: PriceBounds, policy: PricingPolicy, count: int
) -> tuple[np.ndarray, np.ndarray]:
    """Candidate matrix with the current price in column 0, and its feasibility mask."""
    steps = np.linspace(0, 1, count - 1)
    low, high = bounds.low[:, None], np.maximum(bounds.high, bounds.low)[:, None]
    grid = low + (high - low) * steps
    if policy.round_to_price_points:
        rounded = to_price_points(grid)
        inside = (rounded >= low - 1e-9) & (rounded <= high + 1e-9)
        grid = np.where(inside, rounded, grid.round(2))
    prices = np.column_stack([current, grid])
    tolerance = 0.006  # half a cent of rounding, plus float error
    allowed = (prices >= low - tolerance) & (prices <= high + tolerance)
    allowed &= (bounds.low <= bounds.high)[:, None]
    return prices, allowed


def _objective_score(
    products: pd.DataFrame,
    policy: PricingPolicy,
    prices: np.ndarray,
    profit: np.ndarray,
    revenue: np.ndarray,
    units: np.ndarray,
) -> np.ndarray:
    """Expected objective value in dollars (or units), products x candidates."""
    if policy.objective is Objective.REVENUE:
        return revenue
    if policy.objective is Objective.VOLUME:
        return units
    if policy.objective is Objective.REDUCE_INVENTORY:
        weekly = products["base_units"].to_numpy()[:, None] / policy.horizon_weeks
        leftover = products["available_units"].to_numpy()[:, None] - units
        excess = np.maximum(leftover - TARGET_WEEKS_OF_SUPPLY * weekly, 0)
        return profit - EXCESS_STOCK_CHARGE * products["unit_cost"].to_numpy()[:, None] * excess
    if policy.objective is Objective.COMPETITIVE:
        competitor = products["competitor_avg_price"].to_numpy(dtype=float)[:, None]
        gap = np.nan_to_num(np.log(prices / competitor))
        return profit - 10 * revenue[:, [0]] * gap**2
    return profit


def optimize_prices(
    products: pd.DataFrame,
    policy: PricingPolicy | None = None,
    *,
    n_draws: int = 200,
    n_candidates: int = CANDIDATES_PER_PRODUCT,
    seed: int = 0,
) -> pd.DataFrame:
    """Recommend a price for each product.

    Args:
        products: One row per product with ``REQUIRED_COLUMNS``. ``base_units`` is the demand
            forecast over the policy horizon at ``current_price``. Optional columns:
            ``price_floor``, ``price_ceiling``, ``reference_price`` (the price that earns the
            product's usual margin at today's cost) and ``data_quality_flag`` (blank when fine).
        policy: Guardrails and objective.

    Returns:
        One row per product, in input order, with impacts over the policy horizon.
    """
    policy = policy or PricingPolicy()
    missing = set(REQUIRED_COLUMNS) - set(products.columns)
    if missing:
        raise ValueError(f"missing columns: {sorted(missing)}")
    if products.empty:
        return pd.DataFrame()
    products = products.reset_index(drop=True)
    current = products["current_price"].to_numpy(dtype=float)
    if (current <= 0).any() or (products["unit_cost"] <= 0).any():
        raise ValueError("prices and costs must be positive")
    base = np.maximum(products["base_units"].to_numpy(dtype=float), 0)
    available = np.maximum(products["available_units"].to_numpy(dtype=float), 0)
    realization = products["price_realization"].to_numpy(dtype=float)
    unit_total = (products["unit_cost"] + products["variable_cost"]).to_numpy(dtype=float)

    bounds = price_bounds(products, policy)
    prices, allowed = _candidate_prices(current, bounds, policy, n_candidates)
    slopes, level = draw_parameters(
        products["elasticity"].to_numpy(dtype=float),
        products["std_error"].to_numpy(dtype=float),
        products["demand_error"].to_numpy(dtype=float),
        n_draws,
        seed,
    )
    ratio = prices / current[:, None]
    demand = expected_units(
        (base[:, None] * level)[:, None, :], ratio[:, :, None], slopes[:, None, :]
    )
    sold = np.minimum(demand, available[:, None, None])
    unit_margin = prices * realization[:, None] - unit_total[:, None]
    profit_draws = unit_margin[:, :, None] * sold
    delta = profit_draws - profit_draws[:, [0], :]

    units = sold.mean(axis=2)
    profit = profit_draws.mean(axis=2)
    revenue = prices * realization[:, None] * units
    score = _objective_score(products, policy, prices, profit, revenue, units)
    gain = score - score[:, [0]]
    if policy.objective is not Objective.VOLUME:  # the penalty is in dollars, volume is not
        gain = gain - policy.risk_aversion * delta.std(axis=2)
    if policy.objective is not Objective.PROFIT:
        floor = profit[:, [0]] - policy.profit_tolerance * np.abs(profit[:, [0]])
        allowed &= profit >= np.minimum(floor, profit[:, [0]])

    feasible = allowed.any(axis=1)
    must_move = feasible & ~allowed[:, 0]  # the current price breaks a guardrail
    gate = _evidence_gate(policy, ratio, delta, score)
    rows = np.arange(len(products))
    best_alone = np.where(allowed, gain, -np.inf).argmax(axis=1)
    reasons = _review_reasons(
        products, policy, feasible, must_move, unit_margin[:, 0] < 0, gate, best_alone
    )
    flagged = np.array([bool(r) for r in reasons])
    wants_change = gate.worthwhile[rows, best_alone] & gate.material[rows, best_alone]
    escalated = flagged & (wants_change | must_move | ~feasible)

    # Flagged products stay at their current price while the portfolio limits are solved, so
    # the limits hold for the changes actually proposed, not for ones a person may reject.
    standalone = np.where(must_move[:, None], allowed, allowed & gate.passed)
    choice = _solve_portfolio(products, policy, gain, units, allowed, standalone, flagged)
    choice = np.where(escalated, best_alone, choice)
    chosen_delta = delta[rows, choice]
    chosen_price = prices[rows, choice]
    result = pd.DataFrame(
        {
            "product_id": products["product_id"],
            "current_price": current,
            "recommended_price": chosen_price,
            "price_change_pct": chosen_price / current - 1,
            "unit_cost": products["unit_cost"],
            "variable_cost": products["variable_cost"],
            "price_realization": realization,
            "current_margin_pct": unit_margin[:, 0] / (current * realization),
            "projected_margin_pct": unit_margin[rows, choice] / (chosen_price * realization),
            "competitor_avg_price": products["competitor_avg_price"],
            "elasticity": products["elasticity"],
            "elasticity_ci_low": products["elasticity"] - 1.96 * products["std_error"],
            "elasticity_ci_high": products["elasticity"] + 1.96 * products["std_error"],
            "current_demand": units[:, 0],
            "projected_demand": units[rows, choice],
            "current_revenue": revenue[:, 0],
            "current_profit": profit[:, 0],
            "revenue_impact": revenue[rows, choice] - revenue[:, 0],
            "profit_impact": chosen_delta.mean(axis=1),
            "profit_impact_low": np.quantile(chosen_delta, 0.05, axis=1),
            "profit_impact_high": np.quantile(chosen_delta, 0.95, axis=1),
            "probability_of_gain": (chosen_delta > 0).mean(axis=1),
        }
    )
    return _decide(result, products, policy, bounds, choice != 0, escalated, reasons)


@dataclass(frozen=True)
class EvidenceGate:
    """Which candidates are justified on their own merits (products x candidates)."""

    material: np.ndarray
    worthwhile: np.ndarray
    likely: np.ndarray

    @property
    def passed(self) -> np.ndarray:
        gate = self.material & self.worthwhile & self.likely
        gate[:, 0] = True  # keeping the current price needs no evidence
        return gate


def _evidence_gate(
    policy: PricingPolicy, ratio: np.ndarray, delta: np.ndarray, score: np.ndarray
) -> EvidenceGate:
    """Test every candidate for a material move, a large enough gain and good enough odds."""
    material = np.abs(ratio - 1) >= MATERIAL_MOVE
    if policy.objective is not Objective.PROFIT:
        # These objectives give up some profit on purpose. profit_tolerance limits how much.
        return EvidenceGate(material, score > score[:, [0]], np.ones_like(material))
    threshold = policy.min_gain_pct * np.maximum(np.abs(score[:, [0]]), 1.0)
    likely = (delta > 0).mean(axis=2) >= policy.min_probability_of_gain
    return EvidenceGate(material, delta.mean(axis=2) >= threshold, likely)


def _solve_portfolio(
    products: pd.DataFrame,
    policy: PricingPolicy,
    gain: np.ndarray,
    units: np.ndarray,
    allowed: np.ndarray,
    standalone: np.ndarray,
    held: np.ndarray,
) -> np.ndarray:
    """Pick one price per product under the shared limits.

    Only changes that stand on their own evidence are used at first. If they cannot meet the
    limits, any permitted price may be used, because a portfolio limit is a hard constraint.
    """
    minimum_units = _minimum_units(products, policy, units[:, 0])
    for candidates in (standalone, allowed):
        selectable = candidates & ~held[:, None]
        selectable[held, 0] = True
        try:
            return select_portfolio(
                np.where(selectable, gain, 0.0),
                units,
                selectable,
                policy.max_price_changes,
                minimum_units,
            )
        except InfeasiblePortfolioError:
            if candidates is allowed:
                raise
    raise AssertionError("unreachable")


def _minimum_units(
    products: pd.DataFrame, policy: PricingPolicy, current_units: np.ndarray
) -> float | None:
    """Portfolio volume floor in units.

    With a ``reference_price`` column the floor is anchored to demand at that price: the volume
    the business would have at its usual margins. Without an anchor, repeated runs could each
    give up a permitted 3% and drift, and a cost increase could never be passed on.
    """
    if policy.min_portfolio_volume is None:
        return None
    if "reference_price" in products:
        ratio = (products["reference_price"] / products["current_price"]).to_numpy(dtype=float)
        current_units = current_units * ratio ** products["elasticity"].to_numpy(dtype=float)
    return policy.min_portfolio_volume * float(current_units.sum())


def _decide(
    result: pd.DataFrame,
    products: pd.DataFrame,
    policy: PricingPolicy,
    bounds: PriceBounds,
    changed: np.ndarray,
    escalated: np.ndarray,
    reasons: list[list[str]],
) -> pd.DataFrame:
    """Label each choice with an action, confidence, risk and rationale."""
    direction = np.where(result["price_change_pct"] > 0, "increase", "decrease")
    result["action"] = np.where(
        escalated, "manual_review", np.where(changed, direction, "maintain")
    )
    details = [
        {
            "confidence": confidence_label(row, products["reliability"].iat[i]),
            "risk": risk_label(row, products["reliability"].iat[i]),
            "binding_constraints": binding_constraints(row, i, bounds),
            "review_reasons": reasons[i] if escalated[i] else [],
        }
        for i, row in enumerate(result.itertuples(index=False))
    ]
    result = pd.concat([result, pd.DataFrame(details, index=result.index)], axis=1)

    hold = result["action"] == "maintain"
    result.loc[hold, "recommended_price"] = result["current_price"]
    result.loc[hold, "projected_margin_pct"] = result["current_margin_pct"]
    result.loc[hold, "projected_demand"] = result["current_demand"]
    zero_columns = [
        "price_change_pct",
        "revenue_impact",
        "profit_impact",
        "profit_impact_low",
        "profit_impact_high",
        "probability_of_gain",
    ]
    result.loc[hold, zero_columns] = 0.0
    result["rationale"] = [rationale(r, policy) for r in result.itertuples(index=False)]
    result["status"] = np.where(hold, "no_action", "pending")
    return result


def _review_reasons(
    products: pd.DataFrame,
    policy: PricingPolicy,
    feasible: np.ndarray,
    must_move: np.ndarray,
    below_cost: np.ndarray,
    gate: EvidenceGate,
    best_alone: np.ndarray,
) -> list[list[str]]:
    """Why a person, not the engine, should decide on each product (empty when automatic)."""
    quality = products.get("data_quality_flag", pd.Series("", index=products.index)).fillna("")
    found = []
    for i, best in enumerate(best_alone):
        reasons = []
        if not feasible[i]:
            reasons.append("pricing constraints conflict, so no price satisfies all of them")
        if quality.iat[i]:
            reasons.append(quality.iat[i])
        if products["reliability"].iat[i] == "low":
            reasons.append("the elasticity estimate is unreliable")
        if below_cost[i]:
            reasons.append("the product currently sells below cost")
        attractive = gate.worthwhile[i, best] and gate.material[i, best]
        if feasible[i] and not must_move[i] and attractive and not gate.likely[i, best]:
            reasons.append(
                "the chance of a profit gain is below the "
                f"{policy.min_probability_of_gain:.0%} threshold"
            )
        found.append(reasons)
    return found
