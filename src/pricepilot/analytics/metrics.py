"""Metric definitions and the headline overview used by the API, dashboard, PDF and assistant."""

from __future__ import annotations

from typing import Any

import pandas as pd

from pricepilot.services.store import Store

# One source for the wording shown in dashboard tooltips and the data dictionary.
METRIC_DEFINITIONS: dict[str, str] = {
    "revenue": "Invoiced sales after promotional and customer discounts.",
    "gross_profit": "Revenue minus landed product cost.",
    "gross_margin_pct": "Gross profit / revenue.",
    "contribution": "Revenue minus product cost, freight and handling, payment fees and the cost "
    "of returns.",
    "contribution_margin_pct": "Contribution / revenue.",
    "avg_selling_price": "Revenue / units sold.",
    "avg_order_value": "Revenue / number of orders.",
    "price_realization": "Revenue / revenue at list price. The gap is what discounts give away.",
    "stockout_rate": "Share of product-region weeks that ended with no stock on hand.",
    "list_price_index": "Our regular price / average competitor price x 100. Above 100 means we "
    "cost more.",
    "net_price_index": "Our price after promotions / average competitor price x 100.",
    "inventory_turnover": "Annualized cost of goods sold / average inventory at cost.",
    "weeks_of_supply": "Units on hand / average weekly units over the last 13 weeks.",
    "elasticity": "Percent change in units for a 1% price increase, other things equal.",
}

# Shown wherever a projected gain is. A test compares it with docs/results/markets/holdout_v4.
EVIDENCE_NOTE = (
    "In six unfamiliar test markets the engine beat the present managers in only one, and there by "
    "making fewer price changes. About 6% of its first projected gain appeared. Treat projected "
    "gains as ideas to test."
)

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


def overview(store: Store) -> dict[str, Any]:
    """Last 13 weeks against the prior quarter and the same quarter a year earlier.

    Amounts compare as percentage growth. Rates compare as a difference in percentage points.
    """
    periods = store.load("period_comparison").set_index("period")
    dates = store.load("business_date").iloc[0]
    current = periods.loc["current"]
    metrics: dict[str, dict[str, Any]] = {}
    for name in (*ADDITIVE, *RATIOS):
        entry: dict[str, Any] = {"value": float(current[name])}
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


def approval_totals(recommendations: pd.DataFrame) -> dict[str, float | int]:
    """Combined effect of the prices approved so far.

    The engine balances the volume lost to increases against cuts across the whole batch, so a
    reviewer who approves only the increases can lose more volume than the policy allows. Volume
    is valued at today's prices, as the policy does.
    """
    approved = recommendations[recommendations["status"] == "approved"]
    ratio = approved["approved_price"] / approved["current_price"]
    units = approved["current_demand"] * ratio ** approved["elasticity"]
    as_proposed = approved["approved_price"] == approved["recommended_price"]
    units = units.where(~as_proposed, approved["projected_demand"])
    before = (recommendations["current_demand"] * recommendations["current_price"]).sum()
    change = ((units - approved["current_demand"]) * approved["current_price"]).sum()
    return {
        "approved": len(approved),
        "profit_impact": float(approved.loc[as_proposed, "profit_impact"].sum()),
        "changed_by_reviewer": int((~as_proposed).sum()),
        "volume_change_pct": float(change / before) if before else 0.0,
    }
