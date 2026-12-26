"""Idempotent bulk loading: COPY into a staging table, then upsert on the primary key."""

from __future__ import annotations

import io
import logging
from typing import cast

import pandas as pd
import psycopg
from sqlalchemy import Connection, Engine, text

from pricepilot.data.validation import validate_competitor_prices, validate_transaction_items
from pricepilot.database.models import Base

logger = logging.getLogger(__name__)

# Parents before children, so foreign keys always resolve.
LOAD_ORDER = (
    "categories",
    "regions",
    "suppliers",
    "products",
    "customers",
    "competitors",
    "promotions",
    "promotion_products",
    "product_prices",
    "competitor_prices",
    "inventory_snapshots",
    "transactions",
    "transaction_items",
    "returns",
)


def upsert(
    connection: Connection,
    table_name: str,
    frame: pd.DataFrame,
    conflict: list[str] | None = None,
) -> int:
    """Insert rows, updating those whose key already exists. Re-running changes nothing.

    Args:
        conflict: Key columns; defaults to the primary key.
    """
    if frame.empty:
        return 0
    table = Base.metadata.tables[table_name]
    columns = list(frame.columns)
    unknown = set(columns) - set(table.columns.keys())
    if unknown:
        raise ValueError(f"unknown columns for {table_name}: {sorted(unknown)}")
    keys = conflict or [c.name for c in table.primary_key]
    if set(keys) <= set(columns):  # a repeated key in one file: the last row wins
        frame = frame.drop_duplicates(keys, keep="last")
    column_list = ", ".join(columns)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in columns if c not in keys)
    staging = f"staging_{table_name}"

    connection.execute(
        text(
            f"CREATE TEMP TABLE {staging} ON COMMIT DROP AS "
            f"SELECT {column_list} FROM {table_name} WITH NO DATA"
        )
    )
    buffer = io.StringIO()
    frame.to_csv(buffer, index=False, header=False, na_rep="\\N")
    driver = cast(psycopg.Connection, connection.connection.driver_connection)
    with driver.cursor() as cursor:
        copy_sql = f"COPY {staging} ({column_list}) FROM STDIN WITH (FORMAT csv, NULL '\\N')"
        with cursor.copy(copy_sql) as copy:
            copy.write(buffer.getvalue())
    connection.execute(
        text(
            f"INSERT INTO {table_name} ({column_list}) SELECT {column_list} FROM {staging} "
            f"ON CONFLICT ({', '.join(keys)}) "
            + (f"DO UPDATE SET {updates}" if updates else "DO NOTHING")
        )
    )
    connection.execute(text(f"DROP TABLE {staging}"))
    return len(frame)


def load_source_tables(engine: Engine, tables: dict[str, pd.DataFrame]) -> dict[str, int]:
    """Validate and load all source tables in one transaction; returns rows loaded per table."""
    feed = validate_competitor_prices(tables["competitor_prices"])
    lines = validate_transaction_items(tables["transaction_items"])
    tables = {**tables, "competitor_prices": feed.clean, "transaction_items": lines.clean}
    issues = pd.concat([feed.issues, lines.issues], ignore_index=True)

    loaded = {}
    with engine.begin() as connection:
        for name in LOAD_ORDER:
            if name in tables:
                loaded[name] = upsert(connection, name, tables[name])
        loaded["data_quality_issues"] = upsert(
            connection,
            "data_quality_issues",
            issues,
            conflict=["table_name", "rule", "record_key"],
        )
    logger.info("source tables loaded", extra={"rows": loaded})
    return loaded
