"""Shared metric helpers."""

import pandas as pd

from pricepilot.analytics.metrics import recommendation_totals, strategy_losses


def test_strategy_losses_reports_only_scenarios_a_simpler_rule_won() -> None:
    rows = [
        ("Baseline", "Existing pricing", 0.0, 0.0),
        ("Baseline", "Cost-plus", 0.01, 0.03),
        ("Baseline", "PricePilot", 0.02, 0.04),
        ("Baseline", "Perfect information", 0.05, 0.04),
        ("Cost shock", "Existing pricing", 0.0, 0.0),
        ("Cost shock", "Cost-plus", 0.20, -0.25),
        ("Cost shock", "Fixed margin", 0.19, -0.23),
        ("Cost shock", "PricePilot", 0.05, 0.04),
    ]
    columns = ["scenario", "strategy", "contribution_change_pct", "units_change_pct"]
    losses = strategy_losses(pd.DataFrame(rows, columns=columns))
    assert losses.to_dict(orient="records") == [
        {
            "scenario": "Cost shock",
            "winner": "Cost-plus",
            "winner_contribution": 0.20,
            "winner_units": -0.25,
            "own_contribution": 0.05,
            "own_units": 0.04,
        }
    ]


def test_filtered_totals_are_measured_against_the_whole_catalogue() -> None:
    frame = pd.DataFrame(
        {
            "action": ["increase", "manual_review"],
            "status": ["pending", "pending"],
            "current_demand": [100.0, 100.0],
            "projected_demand": [90.0, 50.0],
            "profit_impact": [12.0, 99.0],
            "revenue_impact": [5.0, 1.0],
        }
    )
    totals = recommendation_totals(frame, catalogue_units=1000.0)
    assert totals["units_change_pct"] == -0.01
    assert totals["profit_impact"] == 12.0  # manual-review items are not counted
