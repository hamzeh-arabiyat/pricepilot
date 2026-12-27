"""What a better forecast would be worth. SIMULATED: costs and margins are assumptions.

The datasets hold sales and prices only. Unit cost, holding cost and write-downs below are
assumed, so the money figures show direction and size under those assumptions, nothing more.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from pricepilot.optimization.engine import optimize_prices


@dataclass(frozen=True)
class Costs:
    """Assumptions, as shares of the selling price or of the unit cost."""

    margin: float = 0.40  # of price: lost when demand is not met
    holding_per_year: float = 0.25  # of unit cost
    write_down: float = 0.05  # of unit cost, on units left after four weeks

    @property
    def over(self) -> float:
        """Cost of one unit too many, as a share of price."""
        return (1 - self.margin) * (self.holding_per_year * 4 / 52 + self.write_down)

    @property
    def target(self) -> float:
        """Share of cases in which demand should be covered (the newsvendor ratio)."""
        return self.margin / (self.margin + self.over)


COSTS = {
    "base": Costs(),
    "low margin, costly leftovers": Costs(margin=0.25, write_down=0.20),
    "high margin, cheap leftovers": Costs(margin=0.55, write_down=0.01),
}


def _band(forecast: pd.Series) -> pd.Series:
    return pd.cut(forecast, [-1, 10, 40, 150, np.inf], labels=False)


def safety_factors(past: pd.DataFrame, method: str, target: float) -> pd.Series:
    """Stock per forecast unit that covered ``target`` of past cases, by forecast size."""
    forecast = past[method].clip(lower=1.0)
    ratio = past["actual"] / forecast
    return ratio.groupby(_band(forecast)).quantile(target).reindex(range(4)).ffill().bfill()


def stock_outcome(rows: pd.DataFrame, stock: pd.Series, costs: Costs) -> dict[str, float]:
    """One four-week cycle per row: demand is met from ``stock``, leftovers cost money."""
    sold = np.minimum(rows["actual"], stock)
    short, left = rows["actual"] - sold, stock - sold
    price = rows["price"]
    lost, extra = (short * price).sum() * costs.margin, (left * price).sum() * costs.over
    return {
        "service_level": float(sold.sum() / rows["actual"].sum()),
        "lost_margin": float(lost),
        "leftover_cost": float(extra),
        "total_cost": float(lost + extra),
        "leftover_units": float(left.sum() / rows["actual"].sum()),
        "contribution": float((sold * price).sum() * costs.margin - extra),
    }


def inventory(past: pd.DataFrame, rows: pd.DataFrame, methods: list[str]) -> pd.DataFrame:
    """Stock results per method, with safety stock learned from ``past`` periods only."""
    out = []
    for scenario, costs in COSTS.items():
        for method in methods:
            forecast = rows[method].clip(lower=0.0)
            buffer = _band(forecast.clip(lower=1.0)).map(safety_factors(past, method, costs.target))
            plans = {"stock = forecast": forecast}
            plans["with safety stock"] = forecast.clip(lower=1.0) * buffer.astype(float)
            for policy, stock in plans.items():
                result = stock_outcome(rows, stock, costs)
                out.append({"scenario": scenario, "policy": policy, "method": method, **result})
    return pd.DataFrame(out)


def pricing_stability(
    inputs: pd.DataFrame, past: pd.DataFrame, methods: list[str], draws: int = 40, seed: int = 0
) -> pd.DataFrame:
    """How much forecast error of each method moves PricePilot's own recommendations.

    The demo catalogue's demand forecast stands in for true demand. Each draw multiplies it by
    forecast/actual ratios seen for products of similar rank on the real data, and prices are
    optimised again. Everything else stays the same, including the optimizer's random numbers.
    """
    rng = np.random.default_rng(seed)
    truth = optimize_prices(inputs, seed=1)
    active = truth["action"] != "maintain"
    size = pd.qcut(inputs["base_units"].rank(method="first"), 4, labels=False).to_numpy()
    known = past[past["actual"] > 0]
    rank = pd.qcut(known["actual"].rank(method="first"), 4, labels=False).to_numpy()
    picks = [
        np.array([rng.choice(np.flatnonzero(rank == s)) for s in size]) for _ in range(draws)
    ]  # the same real cases for every method
    out = []
    for method in methods:
        ratio = (known[method] / known["actual"]).to_numpy()
        rows = []
        for pick in picks:
            wrong = inputs.assign(base_units=inputs["base_units"] * ratio[pick])
            other = optimize_prices(wrong, seed=1)
            move = (other["recommended_price"] / truth["recommended_price"] - 1).abs()
            rows.append(
                {"same_action": (other["action"] == truth["action"]).mean(),
                 "price_change_over_1pct": (move > 0.01).mean(),
                 "average_price_change": move.mean(),
                 "active": (other["action"] != "maintain").mean()}
            )  # fmt: skip
        out.append({"method": method, "active_with_true_demand": active.mean(),
                    **pd.DataFrame(rows).mean().to_dict()})  # fmt: skip
    return pd.DataFrame(out)
