"""Pricing strategies compared in the walk-forward evaluation.

Each strategy sees the same observable information a pricing team would have at the decision
date. Only ``Perfect information`` uses the truth. It is not a contender: it shows what the
same engine, under the same limits, could do without estimation error.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from pricepilot.optimization import PricingPolicy, optimize_prices
from pricepilot.optimization.engine import to_price_points
from pricepilot.optimization.portfolio import InfeasiblePortfolioError

EXISTING = "Existing pricing"
PRICEPILOT = "PricePilot"
PERFECT = "Perfect information"


@dataclass(frozen=True)
class Decision:
    """Observable state at one decision date.

    ``products`` holds the optimizer input columns; prices, costs and stock are current.
    """

    products: pd.DataFrame
    history: pd.DataFrame  # usual gross margins, from the year before the evaluation
    previous_cost: np.ndarray
    policy: PricingPolicy
    seed: int
    reviewers_restore_margin: bool = False  # otherwise reviewed items keep their price


def _limit(target: np.ndarray, decision: Decision) -> np.ndarray:
    """Apply the same change limits and price points to every strategy, for a fair race."""
    current = decision.products["current_price"].to_numpy()
    limited = np.clip(
        target,
        current * (1 - decision.policy.max_decrease),
        current * (1 + decision.policy.max_increase),
    )
    return to_price_points(np.where(np.isfinite(limited), limited, current))


def cost_plus(decision: Decision) -> np.ndarray:
    """Mark up current cost by each product's own usual margin."""
    margin = decision.history["usual_margin"].to_numpy()
    return _limit(decision.products["unit_cost"].to_numpy() / (1 - margin), decision)


def cost_plus_higher(decision: Decision) -> np.ndarray:
    """The laziest way to more profit: the usual markup, then 5% on every price."""
    margin = decision.history["usual_margin"].to_numpy()
    return _limit(1.05 * decision.products["unit_cost"].to_numpy() / (1 - margin), decision)


def competitor_matching(decision: Decision) -> np.ndarray:
    """Price at the competitor average."""
    return _limit(decision.products["competitor_avg_price"].to_numpy(dtype=float), decision)


def fixed_margin(decision: Decision) -> np.ndarray:
    """One company-wide gross margin for every product."""
    margin = float(decision.history["company_margin"].iloc[0])
    return _limit(decision.products["unit_cost"].to_numpy() / (1 - margin), decision)


def rule_based(decision: Decision) -> np.ndarray:
    """What a careful analyst might do in a spreadsheet."""
    p = decision.products
    price = p["current_price"].to_numpy(dtype=float)
    target = price * p["unit_cost"].to_numpy() / decision.previous_cost  # pass cost through
    index = np.nan_to_num(price / p["competitor_avg_price"].to_numpy(dtype=float), nan=1.0)
    target = np.where(index > 1.10, target * 0.97, np.where(index < 0.92, target * 1.03, target))
    weeks_of_supply = p["on_hand"] / (p["base_units"] / decision.policy.horizon_weeks).clip(0.1)
    return _limit(np.where(weeks_of_supply > 26, target * 0.95, target), decision)


def pricepilot(decision: Decision) -> np.ndarray:
    """The production engine. Items sent to manual review keep their price unless told otherwise."""
    try:
        result = optimize_prices(
            decision.products, decision.policy, n_draws=64, n_candidates=21, seed=decision.seed
        )
    except InfeasiblePortfolioError:  # no price set restores the volume floor: hold everything
        return decision.products["current_price"].to_numpy(dtype=float)
    apply = result["action"].isin(["increase", "decrease"])
    price = np.where(apply, result["recommended_price"], result["current_price"])
    if decision.reviewers_restore_margin:
        usual = _limit(decision.products["reference_price"].to_numpy(dtype=float), decision)
        price = np.where(result["action"] == "manual_review", usual, price)
    return price


def one_elasticity(decision: Decision) -> np.ndarray:
    """The production engine told that all products are equally price-sensitive.

    Shows how much of the result comes from telling products apart.
    """
    average = decision.products["elasticity"].mean()
    return pricepilot(replace(decision, products=decision.products.assign(elasticity=average)))


STRATEGIES: dict[str, Callable[[Decision], np.ndarray]] = {
    "Cost-plus": cost_plus,
    "Cost-plus and 5% higher": cost_plus_higher,
    "Competitor matching": competitor_matching,
    "Fixed margin": fixed_margin,
    "Rule-based": rule_based,
    "One elasticity for all": one_elasticity,
    PRICEPILOT: pricepilot,
    PERFECT: pricepilot,  # same engine, fed the true elasticities and mean demand
}
