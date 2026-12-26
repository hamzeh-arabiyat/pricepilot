"""Metric definitions and the headline overview used by the API, dashboard, PDF and assistant."""

from __future__ import annotations

import pandas as pd

from pricepilot.services.store import Store

# One source for the wording shown in dashboard tooltips and the data dictionary.
METRIC_DEFINITIONS: dict[str, str] = {
    "revenue": "Invoiced sales after promotional and customer discounts.",
    "gross_profit": "Revenue minus landed product cost.",
    "gross_margin_pct": "Gross profit / revenue.",
    "contribution": "Revenue minus product cost and variable cost (freight, picking and packing).",
    "contribution_margin_pct": "Contribution / revenue.",
    "avg_selling_price": "Revenue / units sold.",
    "avg_order_value": "Revenue / number of orders.",
    "price_realization": "Revenue / revenue at list price. The gap is what discounts give away.",
    "stockout_rate": "Share of product-region weeks that ended with no stock on hand.",
    "price_index": "Our list price / average competitor price x 100. Above 100 means we cost more.",
    "inventory_turnover": "Annualized cost of goods sold / average inventory at cost.",
    "weeks_of_supply": "Units on hand / average weekly units over the last 13 weeks.",
    "elasticity": "Percent change in units for a 1% price increase, other things equal.",
}

ADDITIVE = ("revenue", "gross_profit", "contribution", "units", "orders")
RATIOS = (
    "gross_margin_pct",
    "contribution_margin_pct",
    "avg_selling_price",
    "avg_order_value",
    "price_realization",
    "stockout_rate",
)
COMPARISONS = {"vs_prior_quarter": "prior_quarter", "vs_prior_year": "prior_year"}
RATES = ("gross_margin_pct", "contribution_margin_pct", "price_realization", "stockout_rate")


def strategy_losses(summary: pd.DataFrame) -> pd.DataFrame:
    """Scenarios in which a simpler strategy beat PricePilot, with the best such strategy.

    ``summary`` holds one row per scenario and strategy. Shown wherever the simulation is
    reported, so a good baseline average cannot hide the conditions where the method loses.
    """
    contenders = summary[~summary["strategy"].isin(["Existing pricing", "Perfect information"])]
    best = contenders.loc[contenders.groupby("scenario")["contribution_change_pct"].idxmax()]
    own = summary[summary["strategy"] == "PricePilot"].set_index("scenario")
    lost = best[best["strategy"] != "PricePilot"].reset_index(drop=True)
    return pd.DataFrame(
        {
            "scenario": lost["scenario"],
            "winner": lost["strategy"],
            "winner_contribution": lost["contribution_change_pct"],
            "winner_units": lost["units_change_pct"],
            "own_contribution": lost["scenario"].map(own["contribution_change_pct"]),
            "own_units": lost["scenario"].map(own["units_change_pct"]),
        }
    ).sort_values("winner_contribution", ascending=False, ignore_index=True)


def overview(store: Store) -> dict[str, object]:
    """Last 13 weeks against the prior quarter and the same quarter a year earlier.

    Amounts compare as percentage growth. Rates compare as a difference in percentage points.
    """
    periods = store.load("period_comparison").set_index("period")
    dates = store.load("business_date").iloc[0]
    current = periods.loc["current"]
    metrics = {}
    for name in (*ADDITIVE, *RATIOS):
        entry = {"value": float(current[name])}
        for label, period in COMPARISONS.items():
            before = float(periods.loc[period, name]) if period in periods.index else 0.0
            if name in RATES:
                entry[label] = float(current[name]) - before
            else:
                entry[label] = float(current[name]) / before - 1 if before else None
        entry["comparison_unit"] = "points" if name in RATES else "percent"
        metrics[name] = entry
    return {"period_end": dates["last_week"], "weeks": 13, "metrics": metrics}


def recommendation_totals(
    recommendations: pd.DataFrame, catalogue_units: float | None = None
) -> dict[str, float | int]:
    """Counts by action and projected impact of the changes actually proposed.

    Manual-review items are excluded from the impact: nothing is proposed for them yet.
    Pass ``catalogue_units`` to measure a filtered selection against the whole catalogue.
    """
    counts = recommendations["action"].value_counts()
    proposed = recommendations[recommendations["action"].isin(["increase", "decrease"])]
    units = catalogue_units or recommendations["current_demand"].sum()
    units_change = (proposed["projected_demand"] - proposed["current_demand"]).sum()
    return {
        **{a: int(counts.get(a, 0)) for a in ("increase", "decrease", "maintain", "manual_review")},
        "pending": int((recommendations["status"] == "pending").sum()),
        "profit_impact": float(proposed["profit_impact"].sum()),
        "revenue_impact": float(proposed["revenue_impact"].sum()),
        "units_change_pct": float(units_change / units) if units else 0.0,
    }
