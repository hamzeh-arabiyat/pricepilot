"""What-if projections on the current catalogue. Modeled projections, not forecasts of fact."""

from __future__ import annotations

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from pricepilot.optimization import PricingPolicy, optimize_prices
from pricepilot.optimization.demand_response import draw_parameters, expected_units
from pricepilot.optimization.economics import unit_contribution
from pricepilot.optimization.portfolio import InfeasiblePortfolioError

DRAWS = 200
LABELS = {
    "synthetic": "Modeled projection on synthetic data",
    "business": "Modeled projection on company data",
}


class ScenarioRequest(BaseModel):
    """Shocks as fractions: 0.10 means +10%."""

    model_config = ConfigDict(extra="forbid")

    price_change: float = Field(0.0, ge=-0.5, le=0.5)
    cost_change: float = Field(0.0, ge=-0.5, le=1.0)
    competitor_change: float = Field(0.0, ge=-0.5, le=0.5)
    demand_change: float = Field(0.0, ge=-0.9, le=2.0)
    inventory_change: float = Field(0.0, ge=-1.0, le=5.0)
    min_contribution_margin: float = Field(0.08, ge=0.0, lt=0.9)
    category: str | None = None
    product_id: int | None = None


class ScenarioTotals(BaseModel):
    """Four-week totals for one pricing response."""

    revenue: float
    contribution: float
    units: float
    contribution_margin_pct: float


class ScenarioResult(BaseModel):
    """Baseline, the shock with prices as entered, and the shock with re-optimized prices.

    Re-optimization follows the same policy as the live recommendations, including the floor on
    total volume. ``floor_met`` is false when no prices can meet that floor under the shock. The
    result then keeps every product-level limit only.
    """

    label: str
    products: int
    baseline: ScenarioTotals
    scenario: ScenarioTotals
    reoptimized: ScenarioTotals
    floor_met: bool = True


def _outcome(inputs: pd.DataFrame, price: np.ndarray, repricing_cost: float) -> pd.DataFrame:
    """Average result over the same random draws as the engine, so both report the same gain."""
    ratio = price / inputs["current_price"].to_numpy(dtype=float)
    slopes, level = draw_parameters(
        inputs["elasticity"].to_numpy(dtype=float),
        inputs["std_error"].to_numpy(dtype=float),
        inputs["demand_error"].to_numpy(dtype=float),
        DRAWS,
        seed=0,
    )
    base = inputs["base_units"].to_numpy(dtype=float)[:, None] * level
    demand = expected_units(base, ratio[:, None], slopes)
    units = np.fmin(demand, inputs["available_units"].to_numpy(dtype=float)[:, None]).mean(axis=1)
    net = price * inputs["price_realization"].to_numpy(dtype=float)
    changed = np.abs(ratio - 1) > 1e-9
    return pd.DataFrame(
        {
            "units": units,
            "revenue": units * net,
            "contribution": units * unit_contribution(inputs, net) - repricing_cost * changed,
        }
    )


def _totals(outcome: pd.DataFrame) -> ScenarioTotals:
    revenue = float(outcome["revenue"].sum())
    contribution = float(outcome["contribution"].sum())
    return ScenarioTotals(
        revenue=revenue,
        contribution=contribution,
        units=float(outcome["units"].sum()),
        contribution_margin_pct=contribution / revenue if revenue else 0.0,
    )


def apply_shocks(inputs: pd.DataFrame, request: ScenarioRequest) -> pd.DataFrame:
    """Return inputs after the shocks, before any price response from us."""
    competitor_effect = (1 + request.competitor_change) ** inputs["cross_elasticity"]
    return inputs.assign(
        unit_cost=inputs["unit_cost"] * (1 + request.cost_change),
        reference_price=inputs["reference_price"] * (1 + request.cost_change),
        competitor_avg_price=inputs["competitor_avg_price"] * (1 + request.competitor_change),
        base_units=inputs["base_units"] * (1 + request.demand_change) * competitor_effect,
        available_units=inputs["available_units"] * (1 + request.inventory_change),
    )


def select_products(inputs: pd.DataFrame, request: ScenarioRequest) -> pd.DataFrame:
    """Restrict to the requested category or product."""
    if request.product_id is not None:
        inputs = inputs[inputs["product_id"] == request.product_id]
    if request.category is not None:
        inputs = inputs[inputs["category_name"] == request.category]
    if inputs.empty:
        raise LookupError("no products match the scenario filters")
    return inputs.reset_index(drop=True)


def simulate_scenario(
    inputs: pd.DataFrame, request: ScenarioRequest, origin: str = "synthetic"
) -> ScenarioResult:
    """Project revenue, contribution and volume under shocks, with and without re-pricing."""
    selected = select_products(inputs, request)
    shocked = apply_shocks(selected, request)
    entered = selected["current_price"].to_numpy(dtype=float) * (1 + request.price_change)
    policy = PricingPolicy(min_contribution_margin=request.min_contribution_margin)
    floor_met = True
    try:
        best = optimize_prices(shocked, policy, n_draws=DRAWS)
    except InfeasiblePortfolioError:
        floor_met = False
        without = policy.model_copy(update={"min_portfolio_volume": None})
        best = optimize_prices(shocked, without, n_draws=DRAWS)
    cost = policy.repricing_cost
    today = selected["current_price"].to_numpy(dtype=float)
    actionable = best["action"].isin(["increase", "decrease"])
    optimized = np.where(actionable, best["recommended_price"], best["current_price"])
    return ScenarioResult(
        label=LABELS[origin],
        products=len(selected),
        baseline=_totals(_outcome(selected, today, cost)),
        scenario=_totals(_outcome(shocked, entered, cost)),
        reoptimized=_totals(_outcome(shocked, optimized, cost)),
        floor_met=floor_met,
    )


def price_curve(product: pd.DataFrame, width: float = 0.25, points: int = 51) -> pd.DataFrame:
    """Demand, revenue and profit with 90% bands across prices for one product.

    ``supported`` marks prices within 5% of the range observed in the past year. Results outside
    it extrapolate and should not be trusted.
    """
    row = product.iloc[[0]]
    current = float(row["current_price"].iloc[0])
    prices = np.linspace(current * (1 - width), current * (1 + width), points)
    slopes, level = draw_parameters(
        row["elasticity"].to_numpy(dtype=float),
        row["std_error"].to_numpy(dtype=float),
        row["demand_error"].to_numpy(dtype=float),
        400,
        seed=0,
    )
    demand = expected_units(
        float(row["base_units"].iloc[0]) * level, (prices / current)[:, None], slopes
    )
    units = np.fmin(demand, float(row["available_units"].iloc[0]))
    net = prices * float(row["price_realization"].iloc[0])
    profit = units * unit_contribution(row, net[None, :])[0][:, None]
    low, high = np.quantile(units, [0.05, 0.95], axis=1)
    profit_low, profit_high = np.quantile(profit, [0.05, 0.95], axis=1)
    return pd.DataFrame(
        {
            "price": prices,
            "units": units.mean(axis=1),
            "units_low": low,
            "units_high": high,
            "revenue": units.mean(axis=1) * net,
            "profit": profit.mean(axis=1),
            "profit_low": profit_low,
            "profit_high": profit_high,
            "supported": (prices >= float(row["min_observed_price"].iloc[0]) * 0.95)
            & (prices <= float(row["max_observed_price"].iloc[0]) * 1.05),
        }
    )
