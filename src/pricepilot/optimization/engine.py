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
from pricepilot.optimization.policy import Objective, PricingPolicy
from pricepilot.optimization.portfolio import select_portfolio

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
TARGET_WEEKS_OF_SUPPLY = 13
EXCESS_STOCK_CHARGE = 0.10  # value lost per unit of excess stock carried, as a share of cost
MATERIAL_MOVE = 0.01


@dataclass(frozen=True)
class PriceBounds:
    """Feasible interval per product and which rule sets each end."""

    low: np.ndarray
    high: np.ndarray
    low_rule: np.ndarray
    high_rule: np.ndarray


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
            ``price_floor``, ``price_ceiling``, ``reference_price`` (anchor for the volume floor)
            and ``data_quality_flag`` (text, blank when fine).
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
    selectable = allowed.copy()
    selectable[~feasible, 0] = True  # nothing is feasible: hold the price and escalate
    minimum_units = _minimum_units(products, policy, units[:, 0])
    choice = select_portfolio(
        np.where(selectable, gain, 0.0), units, selectable, policy.max_price_changes, minimum_units
    )
    rows = np.arange(len(products))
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
    objective_gain = score[rows, choice] - score[:, 0]
    return _decide(result, products, policy, bounds, feasible, allowed[:, 0], objective_gain)


def _minimum_units(
    products: pd.DataFrame, policy: PricingPolicy, current_units: np.ndarray
) -> float | None:
    """Portfolio volume floor in units.

    With a ``reference_price`` column the floor is anchored to demand at that price. Without an
    anchor, repeated runs could each give up a permitted 3% and drift far below the floor.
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
    feasible: np.ndarray,
    current_allowed: np.ndarray,
    objective_gain: np.ndarray,
) -> pd.DataFrame:
    """Turn the numerical optimum into an action, with reasons, confidence and risk."""
    quality = products.get("data_quality_flag", pd.Series("", index=products.index)).fillna("")
    decisions = []
    for i, row in enumerate(result.itertuples(index=False)):
        reliability = products["reliability"].iat[i]
        reasons = _review_reasons(
            row, reliability, quality.iat[i], bool(feasible[i]), bool(current_allowed[i]), policy
        )
        moved = abs(row.price_change_pct) >= MATERIAL_MOVE
        threshold = policy.min_gain_pct * max(abs(row.current_profit), 1.0)
        if policy.objective is Objective.PROFIT:
            worthwhile = row.profit_impact >= threshold
        else:
            worthwhile = objective_gain[i] > 0
        must_move = not current_allowed[i]
        if reasons and (moved or not feasible[i]) and (worthwhile or must_move):
            action = "manual_review"
        elif moved and (worthwhile or must_move):
            action = "increase" if row.price_change_pct > 0 else "decrease"
        else:
            action = "maintain"
        decisions.append(
            {
                "action": action,
                "confidence": _confidence(row, reliability),
                "risk": _risk(row, reliability),
                "binding_constraints": _binding(row, i, bounds),
                "review_reasons": reasons if action == "manual_review" else [],
            }
        )
    result = pd.concat([result, pd.DataFrame(decisions, index=result.index)], axis=1)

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
    result["rationale"] = [_rationale(r, policy) for r in result.itertuples(index=False)]
    result["status"] = np.where(hold, "no_action", "pending")
    return result


def _review_reasons(
    row, reliability: str, quality: str, feasible: bool, current_allowed: bool, policy
) -> list[str]:
    reasons = []
    if not feasible:
        reasons.append("pricing constraints conflict, so no price satisfies all of them")
    if quality:
        reasons.append(quality)
    if reliability == "low":
        reasons.append("the elasticity estimate is unreliable")
    if row.current_margin_pct < 0:
        reasons.append("the product currently sells below cost")
    # Other objectives give up some profit on purpose; profit_tolerance already limits how much.
    needs_profit = policy.objective is Objective.PROFIT and current_allowed and feasible
    if needs_profit and row.probability_of_gain < policy.min_probability_of_gain:
        reasons.append(
            f"the chance of a profit gain ({row.probability_of_gain:.0%}) is below the "
            f"{policy.min_probability_of_gain:.0%} threshold"
        )
    return reasons


def _confidence(row, reliability: str) -> str:
    if reliability == "low" or row.probability_of_gain < 0.70:
        return "low"
    if reliability == "high" and row.probability_of_gain >= 0.85:
        return "high"
    return "medium"


def _risk(row, reliability: str) -> str:
    downside = -row.profit_impact_low / max(abs(row.current_profit), 1.0)
    if downside > 0.08 or reliability == "low":
        return "high"
    if downside > 0.03 or abs(row.price_change_pct) > 0.07:
        return "medium"
    return "low"


def _binding(row, i: int, bounds: PriceBounds) -> list[str]:
    """Constraints that stop the price from moving further."""
    slack = max(0.012 * row.current_price, 0.51)
    if row.price_change_pct > 0 and bounds.high[i] - row.recommended_price < slack:
        return [str(bounds.high_rule[i])]
    if row.price_change_pct < 0 and row.recommended_price - bounds.low[i] < slack:
        return [str(bounds.low_rule[i])]
    return []


def _rationale(row, policy: PricingPolicy) -> str:
    """One plain-English paragraph assembled only from computed fields."""
    index = (
        f"Price is {row.current_price / row.competitor_avg_price - 1:+.0%} against competitors. "
        if row.competitor_avg_price == row.competitor_avg_price
        else "No current competitor price. "
    )
    if row.action == "maintain":
        return (
            f"Hold at ${row.current_price:,.2f}. {index}No permitted change offers a large "
            "enough expected gain to justify acting."
        )
    direction = "Raising" if row.price_change_pct > 0 else "Cutting"
    volume = row.projected_demand / row.current_demand - 1 if row.current_demand > 0 else 0.0
    text = (
        f"{direction} price {abs(row.price_change_pct):.1%} to ${row.recommended_price:,.2f} is "
        f"expected to change units by {volume:+.1%} and contribution by "
        f"${row.profit_impact:+,.0f} over {policy.horizon_weeks} weeks "
        f"(90% range ${row.profit_impact_low:+,.0f} to ${row.profit_impact_high:+,.0f}), using an "
        f"elasticity of {row.elasticity:.2f}. {index}"
    )
    if row.binding_constraints:
        text += f"Limited by: {', '.join(row.binding_constraints)}. "
    if row.review_reasons:
        text = f"Manual review: {'; '.join(row.review_reasons)}. Indicative only: {text}"
    return text.strip()
