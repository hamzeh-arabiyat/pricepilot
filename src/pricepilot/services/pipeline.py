"""End-to-end orchestration used by the CLI. The one non-simulation module that may see truth."""

from __future__ import annotations

import logging

import pandas as pd
from sqlalchemy import Engine, inspect

from pricepilot.config import Settings
from pricepilot.data.ingest import load_source_tables, upsert
from pricepilot.database.connection import migrate
from pricepilot.database.models import Base
from pricepilot.database.queries import create_views, read_sql
from pricepilot.econometrics.panel import load_panel
from pricepilot.forecasting.training import TEST_WEEKS
from pricepilot.parallel import default_workers
from pricepilot.services.store import PostgresStore, latest_run
from pricepilot.services.training import record_model_run
from pricepilot.simulation.backtest import build_environment, run_backtest, summarize_backtest
from pricepilot.simulation.evaluation import (
    forecast_noise_floor,
    score_elasticities,
    score_specifications,
)
from pricepilot.simulation.export import observable_tables
from pricepilot.simulation.market import simulate_market
from pricepilot.simulation.parameters import SimulationConfig
from pricepilot.simulation.truth import load_truth, save_truth

logger = logging.getLogger(__name__)


class ForeignDatabaseError(RuntimeError):
    """The target database holds tables that PricePilot did not create."""


def reset_database(engine: Engine) -> None:
    """Drop and re-create the schema, refusing to touch a database used by anything else."""
    present = set(inspect(engine).get_table_names()) - {"alembic_version"}
    foreign = present - set(Base.metadata.tables)
    if foreign:
        raise ForeignDatabaseError(
            f"refusing to reset: found tables not created by PricePilot: {sorted(foreign)[:5]}"
        )
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")
    migrate(engine)


def generate_data(engine: Engine, settings: Settings) -> dict[str, int]:
    """Simulate the market, store the truth on disk and load only observables into PostgreSQL."""
    reset_database(engine)
    market = simulate_market(SimulationConfig.for_scale(settings.scale, settings.seed))
    save_truth(market, settings.ground_truth_dir)
    loaded = load_source_tables(engine, observable_tables(market))
    create_views(engine)
    return loaded


def evaluate(engine: Engine, settings: Settings, quick: bool = False) -> pd.DataFrame:
    """Score models against hidden truth and compare pricing strategies in the simulator."""
    store = PostgresStore(engine)
    market = load_truth(settings.ground_truth_dir)
    panel = load_panel(engine)
    estimates = store.load("elasticities")
    specifications = pd.DataFrame(latest_run(store, "elasticity")["metrics"]["specifications"])
    realization = store.load("product_snapshot").set_index("product_id")["price_realization"]
    workers = default_workers()

    environment = build_environment(
        panel, market, realization, latest_run(store, "forecast")["model_name"], workers
    )
    runs = run_backtest(
        environment,
        baseline_seeds=6 if quick else 20,
        scenario_seeds=3 if quick else 8,
        workers=workers,
    )
    summary = summarize_backtest(runs)
    metrics = {
        "strategy_summary": summary,
        "elasticity_scores": score_elasticities(estimates, market),
        "specification_scores": score_specifications(specifications, market),
        "forecast_noise_floor": forecast_noise_floor(market, TEST_WEEKS),
    }
    with engine.begin() as connection:
        run_id = record_model_run(
            connection,
            "simulation",
            "Walk-forward strategy evaluation",
            panel["week_start"].max(),
            metrics,
        )
        stored = runs.drop(columns="price_changes").assign(model_run_id=run_id)
        upsert(connection, "strategy_results", stored)
    return summary


def is_initialized(engine: Engine) -> bool:
    """Whether the demo data has already been generated in this database."""
    found = read_sql(engine, "SELECT to_regclass('public.v_product_snapshot') IS NOT NULL AS ok")
    return bool(found["ok"].iloc[0])
