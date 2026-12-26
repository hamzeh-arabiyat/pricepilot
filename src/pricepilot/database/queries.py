"""Access to the versioned SQL files in ``sql/``."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import Connection, Engine, text

from pricepilot.config import PROJECT_ROOT

SQL_DIR = PROJECT_ROOT / "sql"
_VIEW = re.compile(r"CREATE (MATERIALIZED )?VIEW (\w+)", re.IGNORECASE)


@dataclass(frozen=True)
class BusinessQuery:
    """A named analytical query and the business question it answers."""

    name: str
    question: str
    sql: str


@lru_cache
def business_queries() -> dict[str, BusinessQuery]:
    """Load every query in ``sql/queries``, keyed by name without its numeric prefix."""
    found = {}
    for path in sorted((SQL_DIR / "queries").glob("*.sql")):
        sql = path.read_text(encoding="utf-8")
        question = next(
            line.removeprefix("-- question:").strip()
            for line in sql.splitlines()
            if line.startswith("-- question:")
        )
        name = path.stem.split("_", 1)[1]
        found[name] = BusinessQuery(name, question, sql)
    return found


def _numeric(frame: pd.DataFrame) -> pd.DataFrame:
    """Convert Decimal columns (NUMERIC) to float for analysis."""
    for column in [c for c in frame.columns if frame[c].dtype == object]:
        first = frame[column].dropna()
        if len(first) and isinstance(first.iloc[0], Decimal):
            frame[column] = frame[column].astype(float)
    return frame


def read_sql(
    source: Engine | Connection, sql: str, params: dict[str, Any] | None = None
) -> pd.DataFrame:
    """Run a parameterised statement and return a DataFrame with float (not Decimal) columns."""
    if isinstance(source, Engine):
        with source.connect() as connection:
            return read_sql(connection, sql, params)
    result = source.execute(text(sql), params or {})
    return _numeric(pd.DataFrame(result.fetchall(), columns=list(result.keys())))


def run_query(engine: Engine, name: str) -> pd.DataFrame:
    """Run one of the named business queries."""
    return read_sql(engine, business_queries()[name].sql)


def _view_files() -> list[Path]:
    return sorted((SQL_DIR / "views").glob("*.sql"))


def _view_name(path: Path) -> tuple[str, str]:
    """Kind and name of the view a file creates."""
    match = _VIEW.search(path.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"{path.name} does not create a view")
    return "MATERIALIZED VIEW" if match.group(1) else "VIEW", match.group(2)


def create_views(engine: Engine) -> None:
    """Drop and recreate all views. Safe to run after every migration."""
    definitions = [(path, _view_name(path)) for path in _view_files()]
    with engine.begin() as connection:
        for _, (kind, name) in reversed(definitions):
            connection.execute(text(f"DROP {kind} IF EXISTS {name} CASCADE"))
        for path, _ in definitions:
            connection.exec_driver_sql(path.read_text(encoding="utf-8"))
    refresh_materialized_views(engine)


def refresh_materialized_views(engine: Engine) -> None:
    """Refresh the weekly fact table after new source data arrives."""
    with engine.begin() as connection:
        connection.execute(text("REFRESH MATERIALIZED VIEW mv_product_week"))
        connection.execute(text("ANALYZE"))
