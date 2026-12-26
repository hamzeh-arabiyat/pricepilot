"""Shared fixtures. Integration tests run on a small market loaded into a real PostgreSQL."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import Engine, create_engine, text

from pricepilot.simulation.export import observable_tables
from pricepilot.simulation.market import Market, simulate_market
from pricepilot.simulation.parameters import SimulationConfig

TEST_CONFIG = SimulationConfig(
    n_products=60, n_retail_customers=300, n_wholesale_customers=40, seed=11
)


@pytest.fixture(scope="session")
def market() -> Market:
    return simulate_market(TEST_CONFIG)


@pytest.fixture(scope="session")
def tables(market: Market) -> dict[str, pd.DataFrame]:
    return observable_tables(market)


@pytest.fixture(scope="session")
def database_url():
    """A throwaway database: PRICEPILOT_TEST_DATABASE_URL if set, else an embedded server."""
    configured = os.environ.get("PRICEPILOT_TEST_DATABASE_URL")
    if configured:
        from pricepilot.database.connection import normalize_url

        yield normalize_url(configured)
        return
    pytest.importorskip("pixeltable_pgserver")
    from pricepilot.database.connection import _embedded_servers, start_embedded_server

    directory = Path(tempfile.mkdtemp(prefix="pp-test-"))
    yield start_embedded_server(directory)
    _embedded_servers.pop(directory.resolve()).cleanup()
    shutil.rmtree(directory, ignore_errors=True)


@pytest.fixture(scope="session")
def engine(database_url: str, tables: dict[str, pd.DataFrame]) -> Engine:
    """Migrated, loaded database shared by the integration tests."""
    from pricepilot.data.ingest import load_source_tables
    from pricepilot.database.connection import migrate
    from pricepilot.database.queries import create_views

    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    migrate(engine)
    load_source_tables(engine, tables)
    create_views(engine)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def panel(engine: Engine) -> pd.DataFrame:
    from pricepilot.econometrics.panel import load_panel

    return load_panel(engine)


@pytest.fixture(scope="session")
def models_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("artifacts") / "models"


@pytest.fixture(scope="session")
def trained(engine: Engine, models_dir: Path) -> Engine:
    """Database with trained models, a fresh competitor feed, alerts and one batch."""
    from pricepilot.services import monitoring
    from pricepilot.services.recommendations import generate_recommendations
    from pricepilot.services.training import train_models

    train_models(engine, models_dir, bootstrap_draws=20)
    monitoring.refresh_competitor_prices(engine, seed=1)
    monitoring.detect_competitor_alerts(engine)
    generate_recommendations(engine, actor="test")
    return engine


@pytest.fixture(scope="session")
def store(trained: Engine):
    from pricepilot.services.store import PostgresStore

    return PostgresStore(trained)


@pytest.fixture
def optimizer_inputs() -> pd.DataFrame:
    """Four hand-checkable products. Optimal unconstrained price = cost * e / (1 + e)."""
    return pd.DataFrame(
        {
            "product_id": [1, 2, 3, 4],
            "current_price": [100.0, 100.0, 100.0, 10.0],
            "unit_cost": [55.0, 55.0, 55.0, 5.5],
            "variable_cost": [5.0, 5.0, 5.0, 0.5],
            "price_realization": [1.0, 1.0, 1.0, 1.0],
            "competitor_avg_price": [100.0, 100.0, 100.0, 10.0],
            # optimum: 120 (under-priced), 80 (over-priced), 100 (already right), 12
            "elasticity": [-2.0, -4.0, -2.5, -2.0],
            "std_error": [0.1, 0.1, 0.1, 0.1],
            "reliability": ["high"] * 4,
            "base_units": [100.0, 100.0, 100.0, 100.0],
            "available_units": [1e6] * 4,
            "demand_error": [0.05] * 4,
            "min_observed_price": [70.0, 70.0, 70.0, 7.0],
            "max_observed_price": [130.0, 130.0, 130.0, 13.0],
        }
    )


@pytest.fixture
def rng() -> np.random.Generator:
    return np.random.default_rng(0)
