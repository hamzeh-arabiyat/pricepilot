"""One read interface over two back ends: live PostgreSQL, or a read-only file snapshot.

The snapshot holds the results of the same SQL, so a hosted demo shows real pipeline output
without needing a database.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Protocol

import pandas as pd
from sqlalchemy import Engine

from pricepilot.config import get_settings
from pricepilot.database.connection import get_engine
from pricepilot.database.queries import SQL_DIR, business_queries, read_sql
from pricepilot.optimization.inputs import build_inputs

JSON_COLUMNS = ("parameters", "metrics", "details", "binding_constraints")


class DatasetNotFoundError(KeyError):
    """The requested dataset is not on the allowlist."""


@lru_cache
def dataset_sql() -> dict[str, str]:
    """Allowlisted datasets: the business queries plus application datasets."""
    application = {
        path.stem: path.read_text(encoding="utf-8")
        for path in sorted((SQL_DIR / "datasets").glob("*.sql"))
    }
    return {name: query.sql for name, query in business_queries().items()} | application


class Store(Protocol):
    """Read access to named datasets."""

    read_only: bool

    def load(self, name: str) -> pd.DataFrame: ...


class PostgresStore:
    """Runs the named SQL against the live database."""

    read_only = False

    def __init__(self, engine: Engine | None = None) -> None:
        self.engine = engine or get_engine()

    def load(self, name: str) -> pd.DataFrame:
        if name not in dataset_sql():
            raise DatasetNotFoundError(name)
        return read_sql(self.engine, dataset_sql()[name])


class SnapshotStore:
    """Reads Parquet files written by :func:`export_snapshot`."""

    read_only = True

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        if not (directory / "manifest.json").exists():
            raise FileNotFoundError(f"no snapshot in {directory}; run `pricepilot snapshot`")

    def load(self, name: str) -> pd.DataFrame:
        if name not in dataset_sql():
            raise DatasetNotFoundError(name)
        frame = pd.read_parquet(self.directory / f"{name}.parquet")
        for column in frame.columns.intersection(JSON_COLUMNS):
            frame[column] = frame[column].map(json.loads)
        return frame


def export_snapshot(store: Store, directory: Path) -> int:
    """Write every dataset to ``directory``; returns the total size in bytes."""
    # Keep the folder itself: sync tools such as OneDrive can hold it open for a moment.
    directory.mkdir(parents=True, exist_ok=True)
    for old in (*directory.glob("*.parquet"), *directory.glob("manifest.json")):
        old.unlink()
    rows = {}
    for name in dataset_sql():
        frame = store.load(name)
        for column in frame.columns.intersection(JSON_COLUMNS):
            frame[column] = frame[column].map(json.dumps)
        frame.to_parquet(directory / f"{name}.parquet", index=False, compression="zstd")
        rows[name] = len(frame)
    manifest = {"data": "synthetic", "products": rows["product_snapshot"], "rows": rows}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return sum(path.stat().st_size for path in directory.iterdir())


@lru_cache
def get_store() -> Store:
    """The store selected by ``PRICEPILOT_STORE``."""
    settings = get_settings()
    if settings.store == "snapshot":
        return SnapshotStore(settings.snapshot_dir)
    return PostgresStore()


def latest_run(store: Store, model_type: str) -> dict | None:
    """Newest model run of a type as a dict, or None before the first training."""
    runs = store.load("model_runs")
    runs = runs[runs["model_type"] == model_type]
    return None if runs.empty else runs.iloc[0].to_dict()


def load_optimizer_inputs(store: Store, horizon_weeks: int = 4) -> pd.DataFrame:
    """Current optimizer inputs for every product, from any store."""
    forecast_run = latest_run(store, "forecast")
    if forecast_run is None or latest_run(store, "elasticity") is None:
        raise RuntimeError("models have not been trained yet; run `pricepilot train`")
    return build_inputs(
        snapshot=store.load("product_snapshot"),
        forecast=store.load("forecast_next"),
        elasticities=store.load("elasticities"),
        price_range=store.load("price_range"),
        relative_error=forecast_run["metrics"]["relative_error"],
        as_of=pd.Timestamp(store.load("business_date")["last_feed_date"].iloc[0]),
        horizon_weeks=horizon_weeks,
    )
