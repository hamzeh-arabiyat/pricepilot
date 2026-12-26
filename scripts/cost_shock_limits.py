"""Find out which limits hold PricePilot back when supplier costs jump.

Cost-plus earns more than PricePilot in the "Supplier costs +15%" scenario. This script removes
PricePilot's limits one at a time to show how much of the gap each explains. It needs a built
database and takes about two minutes at full scale.

    python scripts/cost_shock_limits.py
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from pricepilot.config import get_settings
from pricepilot.database.connection import get_engine
from pricepilot.econometrics.panel import load_panel
from pricepilot.optimization import PricingPolicy
from pricepilot.services.store import PostgresStore
from pricepilot.simulation.backtest import (
    Scenario,
    build_environment,
    run_backtest,
    summarize_backtest,
)
from pricepilot.simulation.truth import load_truth

OUTPUT = Path("docs/results/cost_shock_limits.csv")
COST_SHOCK = 1.15
UNLIMITED = 5.0  # wide enough never to bind within the 10% change limit
CASES: tuple[tuple[str, str, PricingPolicy], ...] = (
    ("Default limits", "starting prices", PricingPolicy()),
    ("No volume floor", "off", PricingPolicy()),
    ("Also no past-price range", "off", PricingPolicy(price_support_margin=UNLIMITED)),
    (
        "Also no competitor premium limit",
        "off",
        PricingPolicy(price_support_margin=UNLIMITED, max_premium_to_competitors=None),
    ),
)
STRATEGIES = ("Existing prices", "Cost-plus", "PricePilot", "Perfect information")


def main() -> None:
    """Run each case and save one row per case and strategy."""
    engine = get_engine()
    market = load_truth(get_settings().ground_truth_dir)
    realization = PostgresStore(engine).load("product_snapshot").set_index("product_id")
    environment = build_environment(
        load_panel(engine), market, realization["price_realization"], workers=6
    )
    tables = []
    for label, floor, policy in CASES:
        scenario = Scenario("Cost shock", cost_factor=COST_SHOCK, volume_floor=floor)
        runs = run_backtest(
            environment, [scenario], policy, scenario_seeds=8, strategies=STRATEGIES, workers=6
        )
        tables.append(summarize_backtest(runs).assign(limits=label))
    columns = ["limits", "strategy", "contribution_change_pct", "units_change_pct"]
    result = pd.concat(tables)[columns]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(OUTPUT, index=False, float_format="%.5f", lineterminator="\n")
    print(result.to_string(index=False))


if __name__ == "__main__":
    main()
