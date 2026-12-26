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
from pricepilot.optimization.economics import net_price_for_margin, unit_contribution
from pricepilot.optimization.explanations import (
    PriceBounds,
    binding_constraints,
    confidence_label,
    failure_conditions,
    rationale,
    risk_label,
)
from pricepilot.optimization.inputs import RIVAL_DOUBTS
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
ENGINE_VERSION = 5  # raise when the logic changes, so stored batches are not reused
TARGET_WEEKS_OF_SUPPLY = 13
EXCESS_STOCK_CHARGE = 0.10  # value lost per unit of excess stock carried, as a share of cost
MATERIAL_MOVE = 0.01
VOLUME_FLOOR = "portfolio volume floor"
OPTIMIZED, PASS_THROUGH = "optimized", "cost pass-through"
# Doubts about demand. They do not stop a business from passing on a higher supplier cost.
UNRELIABLE = "the elasticity estimate is unreliable"
UNLIKELY = "the chance of a profit gain is below the {:.0%} threshold"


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
    realization = products["price_realization"].to_numpy(dtype=float)
    nothing = np.full(len(products), np.nan)

    def optional(column: str) -> np.ndarray:
        return products[column].to_numpy(dtype=float) if column in products else nothing

    floors = {
        "minimum margin": net_price_for_margin(products, policy.min_contribution_margin)
        / realization,
        "largest customer discount": net_price_for_margin(products, 0.0)
        / optional("lowest_realization"),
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
    usable = np.ones_like(grid, dtype=bool)
    if policy.round_to_price_points:
        rounded = to_price_points(grid)
        inside = (rounded >= low - 1e-9) & (rounded <= high + 1e-9)
        # Other endings are used only where no regular price point fits between the limits.
        fits = inside.any(axis=1, keepdims=True)
        grid, usable = np.where(fits, rounded, grid.round(2)), inside | ~fits
    prices = np.column_stack([current, grid])
    tolerance = 0.006  # half a cent of rounding, plus float error
    allowed = (prices >= low - tolerance) & (prices <= high + tolerance)
    allowed &= (bounds.low <= bounds.high)[:, None]
    allowed[:, 1:] &= usable
    return prices, allowed


def pass_through_prices(
    products: pd.DataFrame, bounds: PriceBounds, policy: PricingPolicy
) -> np.ndarray:
    """Price that adds, dollar for dollar, the supplier increase today's price does not cover.

    The increase is measured from the product's usual cost, or from the cost at the last price
    change if that was lower. Earlier partial increases count: only the part still missing
    compared with the usual margin is added. NaN where the missing part is small or no permitted
    price point exists.
    """
    known = [c for c in ("cost_at_last_price", "usual_cost") if c in products]
    if policy.pass_through_trigger is None or not known:
        return np.full(len(products), np.nan)
    current = products["current_price"].to_numpy(dtype=float)
    cost = products["unit_cost"].to_numpy(dtype=float)
    missing = cost - products[known].min(axis=1).to_numpy(dtype=float)
    if "reference_price" in products:
        reference = products["reference_price"].to_numpy(dtype=float)
        missing = np.fmin(missing, cost * (1 - current / reference))
    target = np.minimum(current + missing, bounds.high)
    if policy.round_to_price_points:
        target = _whole_price_points(target)  # round down, so the limits still hold
    valid = (missing >= policy.pass_through_trigger * (cost - missing)) & (target >= bounds.low)
    return np.where(valid & (target >= current * (1 + MATERIAL_MOVE)), target.round(2), np.nan)


def _whole_price_points(price: np.ndarray, up: np.ndarray | bool = False) -> np.ndarray:
    """Nearest .99 (or .49 below $20) price at or below ``price``, or at or above it if ``up``."""
    step = np.where(price < 20, 0.5, 1.0)
    steps = (price + 0.01) / step
    return np.where(up, np.ceil(steps - 1e-9), np.floor(steps + 1e-9)) * step - 0.01


def nearest_permitted_prices(
    products: pd.DataFrame, bounds: PriceBounds, policy: PricingPolicy
) -> np.ndarray:
    """A first step for products whose limits contradict each other. NaN for all others.

    Typical case: a product sells at a loss, and the price that restores the minimum margin is
    further away than one change may go. The step goes as far towards it as the other limit
    allows. It is only ever shown to a reviewer: the engine never proposes it by itself.
    """
    current = products["current_price"].to_numpy(dtype=float)
    too_low = current < bounds.low
    target = np.where(too_low, bounds.high, bounds.low)
    if policy.round_to_price_points:
        target = _whole_price_points(target, up=~too_low)
    helps = np.where(too_low, target > current, target < current)
    material = np.abs(target / current - 1) >= MATERIAL_MOVE
    usable = (bounds.low > bounds.high) & helps & material & (target > 0)
    return np.where(usable, target.round(2), np.nan)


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
            product's usual margin at today's cost), ``usual_cost``, ``cost_at_last_price``,
            ``return_rate``,
            ``fee_rate``, ``lowest_realization`` (net over list price of the best customer
            tier) and ``data_quality_flag`` (blank when fine). Unknown stock counts as enough.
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
    available = np.maximum(products["available_units"].fillna(np.inf).to_numpy(dtype=float), 0)
    realization = products["price_realization"].to_numpy(dtype=float)

    bounds = price_bounds(products, policy)
    prices, allowed = _candidate_prices(current, bounds, policy, n_candidates)
    # The last column is the cost pass-through price, which only the fallback below may choose, or
    # the first step shown to a reviewer when the limits contradict each other. Never both.
    pass_through = pass_through_prices(products, bounds, policy)
    extra = np.fmax(pass_through, nearest_permitted_prices(products, bounds, policy))
    prices = np.column_stack([prices, np.where(np.isnan(extra), current, extra)])
    allowed = np.column_stack([allowed, np.zeros(len(products), dtype=bool)])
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
    unit_margin = unit_contribution(products, prices * realization[:, None])
    profit_draws = unit_margin[:, :, None] * sold
    profit_draws -= policy.repricing_cost * (np.abs(ratio - 1) > 1e-9)[:, :, None]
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
        products, policy, bounds, feasible, must_move, unit_margin[:, 0] < 0, gate, best_alone
    )
    flagged = np.array([bool(r) for r in reasons])
    wants_change = gate.worthwhile[rows, best_alone] & gate.material[rows, best_alone]
    escalated = flagged & (wants_change | must_move | ~feasible)
    # Passing on a higher supplier cost is the default, so here the burden of proof is reversed: it
    # is skipped only if a loss is likely. The forecast holds rivals' prices fixed although they
    # often face the same increase, so it understates the case for passing it on.
    only_demand_doubt = np.array([bool(r) and all(_is_demand_doubt(x) for x in r) for r in reasons])
    no_case = ~(allowed & gate.passed)[:, 1:].any(axis=1)  # nothing else to recommend
    fallback = (
        (only_demand_doubt | (~flagged & no_case))
        & ~np.isnan(pass_through)
        & ((delta[:, -1] > 0).mean(axis=1) >= 1 - policy.min_probability_of_gain)
    )
    escalated &= ~fallback

    # Flagged products keep a fixed price while the portfolio limits are solved, so the limits
    # hold for the changes actually proposed, not for ones a person may reject.
    pinned = flagged | fallback
    fixed = np.where(fallback, prices.shape[1] - 1, 0)
    standalone = np.where(must_move[:, None], allowed, allowed & gate.passed)
    sales_value = units * (current * realization)[:, None]
    unlimited = _solve_portfolio(None, None, gain, sales_value, allowed, standalone, pinned, fixed)
    choice = _solve_portfolio(
        policy.max_price_changes,
        _minimum_volume(products, policy, sales_value[:, 0]),
        gain,
        sales_value,
        allowed,
        standalone,
        pinned,
        fixed,
    )
    limited = choice != unlimited
    choice = np.where(escalated, best_alone, choice)
    choice = np.where(feasible, choice, prices.shape[1] - 1)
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
            "basis": np.where(fallback, PASS_THROUGH, OPTIMIZED),
            "breakeven_elasticity": _breakeven(
                unit_margin[:, 0], unit_margin[rows, choice], chosen_price / current
            ),
            "price_without_limit": prices[rows, unlimited],
            "gain_without_limit": delta[rows, unlimited].mean(axis=1),
            "current_revenue": revenue[:, 0],
            "current_profit": profit[:, 0],
            "revenue_impact": revenue[rows, choice] - revenue[:, 0],
            "profit_impact": chosen_delta.mean(axis=1),
            "profit_impact_low": np.quantile(chosen_delta, 0.05, axis=1),
            "profit_impact_high": np.quantile(chosen_delta, 0.95, axis=1),
            "probability_of_gain": (chosen_delta > 0).mean(axis=1),
        }
    )
    return _decide(result, products, policy, bounds, choice != 0, escalated, limited, reasons)


def _is_demand_doubt(reason: str) -> bool:
    return reason in (UNRELIABLE, *RIVAL_DOUBTS) or reason.startswith(UNLIKELY.split("{")[0])


def _breakeven(before: np.ndarray, after: np.ndarray, ratio: np.ndarray) -> np.ndarray:
    """Elasticity at which the new price earns exactly as much as the old one.

    NaN for a product sold at a loss: losing sales then reduces the loss, so there is none.
    """
    with np.errstate(divide="ignore", invalid="ignore"):
        value = np.log(before / after) / np.log(ratio)
    return np.where((before > 0) & np.isfinite(value) & (np.abs(ratio - 1) > 1e-9), value, np.nan)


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
    threshold = np.maximum(policy.min_gain_pct * np.abs(score[:, [0]]), policy.min_gain_dollars)
    needed = np.where(ratio < 1, policy.min_probability_for_cuts, policy.min_probability_of_gain)
    likely = (delta > 0).mean(axis=2) >= needed
    return EvidenceGate(material, delta.mean(axis=2) >= threshold, likely)


def _solve_portfolio(
    max_changes: int | None,
    minimum_volume: float | None,
    gain: np.ndarray,
    volume: np.ndarray,
    allowed: np.ndarray,
    standalone: np.ndarray,
    held: np.ndarray,
    fixed: np.ndarray,
) -> np.ndarray:
    """Pick one price per product under the shared limits. ``held`` products take ``fixed``.

    Only changes that stand on their own evidence are used at first. If they cannot meet the
    limits, any permitted price may be used, because a portfolio limit is a hard constraint.
    """
    rows = np.flatnonzero(held)
    for candidates in (standalone, allowed):
        selectable = candidates & ~held[:, None]
        selectable[rows, fixed[rows]] = True
        try:
            return select_portfolio(
                np.where(selectable, gain, 0.0), volume, selectable, max_changes, minimum_volume
            )
        except InfeasiblePortfolioError:
            if candidates is allowed:
                raise
    raise AssertionError("unreachable")


def _minimum_volume(
    products: pd.DataFrame, policy: PricingPolicy, current_volume: np.ndarray
) -> float | None:
    """Portfolio volume floor, in units valued at today's prices.

    Counting pieces instead would let the loss of a $7 filter weigh as much as that of a $340
    tire. With a ``reference_price`` column the floor is anchored to demand at that price: the
    volume the business would have at its usual margins. Without an anchor, repeated runs could
    each give up a permitted 3% and drift, and a cost increase could never be passed on.
    """
    if policy.min_portfolio_volume is None:
        return None
    if "reference_price" in products:
        ratio = (products["reference_price"] / products["current_price"]).to_numpy(dtype=float)
        current_volume = current_volume * ratio ** products["elasticity"].to_numpy(dtype=float)
    return policy.min_portfolio_volume * float(current_volume.sum())


def _decide(
    result: pd.DataFrame,
    products: pd.DataFrame,
    policy: PricingPolicy,
    bounds: PriceBounds,
    changed: np.ndarray,
    escalated: np.ndarray,
    limited: np.ndarray,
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
            "binding_constraints": binding_constraints(row, i, bounds)
            + ([VOLUME_FLOOR] if limited[i] and not escalated[i] else []),
            "review_reasons": reasons[i] if escalated[i] else [],
        }
        for i, row in enumerate(result.itertuples(index=False))
    ]
    result = pd.concat([result, pd.DataFrame(details, index=result.index)], axis=1)

    hold = result["action"] == "maintain"
    result["breakeven_elasticity"] = result["breakeven_elasticity"].mask(hold)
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
    result["failure_conditions"] = [
        failure_conditions(r, policy) for r in result.itertuples(index=False)
    ]
    result["status"] = np.where(hold, "no_action", "pending")
    return result


def _review_reasons(
    products: pd.DataFrame,
    policy: PricingPolicy,
    bounds: PriceBounds,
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
            reasons.append(
                "pricing constraints conflict, so no price satisfies all of them "
                f"({bounds.low_rule[i]}: at least ${bounds.low[i]:,.2f}, "
                f"{bounds.high_rule[i]}: at most ${bounds.high[i]:,.2f})"
            )
        if quality.iat[i]:
            reasons.append(quality.iat[i])
        if products["reliability"].iat[i] == "low":
            reasons.append(UNRELIABLE)
        if below_cost[i]:
            reasons.append("the product currently sells below cost")
        attractive = gate.worthwhile[i, best] and gate.material[i, best]
        if feasible[i] and not must_move[i] and attractive and not gate.likely[i, best]:
            reasons.append(UNLIKELY.format(policy.min_probability_of_gain))
        found.append(reasons)
    return found
