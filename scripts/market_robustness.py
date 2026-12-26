"""Repeat the strategy comparison in several independently generated markets.

The main backtest varies customer luck inside ONE simulated market. This script varies the market
itself (products, costs, competitors and true elasticities), re-estimates everything and reports
each market's result. It works in a temporary database and takes about two minutes per market.

    python scripts/market_robustness.py --seeds 1 2 3 4 5
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text

from pricepilot.config import get_settings
from pricepilot.database.connection import get_engine
from pricepilot.econometrics.panel import load_panel
from pricepilot.services.pipeline import generate_data
from pricepilot.services.store import PostgresStore
from pricepilot.simulation.backtest import (
    SCENARIOS,
    build_environment,
    run_backtest,
    summarize_backtest,
)
from pricepilot.simulation.truth import load_truth

DATABASE = "pricepilot_robustness"
OUTPUT = Path("docs/results/market_robustness.csv")


def run_market(engine, seed: int, workers: int) -> pd.DataFrame:
    """Generate one market, refit the models and compare the strategies."""
    with tempfile.TemporaryDirectory() as folder:
        settings = get_settings().model_copy(update={"seed": seed, "data_dir": Path(folder)})
        generate_data(engine, settings)
        market = load_truth(settings.ground_truth_dir)
    snapshot = PostgresStore(engine).load("product_snapshot").set_index("product_id")
    environment = build_environment(
        load_panel(engine), market, snapshot["price_realization"], workers=workers
    )
    baseline = [s for s in SCENARIOS if s.name == "Baseline"]
    runs = run_backtest(environment, baseline, baseline_seeds=6, workers=workers)
    return summarize_backtest(runs).assign(market_seed=seed)


def main() -> None:
    """Run every requested market and save one row per market and strategy."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    admin = create_engine(get_engine().url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {DATABASE}"))
    engine = create_engine(admin.url.set(database=DATABASE))
    columns = [
        "market_seed", "strategy", "contribution_change_pct", "units_change_pct",
        "revenue_change_pct", "worst_seed",
    ]  # fmt: skip
    results = []
    try:
        for seed in args.seeds:
            results.append(run_market(engine, seed, args.workers)[columns])
            OUTPUT.parent.mkdir(parents=True, exist_ok=True)
            table = pd.concat(results)
            table.to_csv(OUTPUT, index=False, float_format="%.5f", lineterminator="\n")
            row = results[-1].set_index("strategy").loc["PricePilot"]
            print(
                f"market {seed}: PricePilot {row['contribution_change_pct']:+.2%} contribution, "
                f"{row['units_change_pct']:+.2%} units",
                flush=True,
            )
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f"DROP DATABASE {DATABASE} WITH (FORCE)"))
        admin.dispose()


if __name__ == "__main__":
    main()
