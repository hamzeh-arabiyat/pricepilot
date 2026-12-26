"""Competitor feed refresh, price-change alerts, data-quality checks and workflow logging."""

from __future__ import annotations

import logging
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import Connection, Engine, func, select, text
from sqlalchemy.dialects.postgresql import insert

from pricepilot.data.ingest import upsert
from pricepilot.data.validation import validate_competitor_prices
from pricepilot.database.models import WorkflowRun
from pricepilot.database.queries import read_sql
from pricepilot.services.store import PostgresStore, data_origin
from pricepilot.simulation.export import next_competitor_feed

logger = logging.getLogger(__name__)

REVIEW_MOVE = 0.10  # a rival move this large always gets a human look
REVIEW_REVENUE = 100.0  # as does an estimated weekly revenue effect above this many dollars
MIN_FEED_COVERAGE = 0.60


def refresh_competitor_prices(engine: Engine, seed: int) -> dict[str, object]:
    """Load the next synthetic competitor feed. Re-running the same week changes nothing.

    Invented prices are never added to a company's own data. Its competitor prices arrive with
    the import, so there this step does nothing.
    """
    if data_origin(PostgresStore(engine)) != "synthetic":
        return {"observed_date": None, "rows_loaded": 0, "rows_rejected": 0, "skipped": True}
    history = read_sql(
        engine,
        """
        SELECT DISTINCT ON (competitor_id, product_id) competitor_id, product_id, price
        FROM competitor_prices, v_business_date b
        WHERE observed_date <= b.last_week
        ORDER BY competitor_id, product_id, observed_date DESC
        """,
    )
    as_of = pd.Timestamp(PostgresStore(engine).load("business_date")["as_of_date"].iloc[0])
    result = validate_competitor_prices(
        next_competitor_feed(history, as_of, seed),
        reference=history.groupby("product_id")["price"].median(),
        known_products=set(read_sql(engine, "SELECT product_id FROM products")["product_id"]),
    )
    with engine.begin() as connection:
        loaded = upsert(connection, "competitor_prices", result.clean)
        upsert(
            connection,
            "data_quality_issues",
            result.issues,
            conflict=["table_name", "rule", "record_key"],
        )
    return {
        "observed_date": str(as_of.date()),
        "rows_loaded": loaded,
        "rows_rejected": len(result.issues),
        "skipped": False,
    }


def check_data_quality(engine: Engine) -> dict[str, object]:
    """Blocking checks run before any pricing decision is generated."""
    checks = read_sql(
        engine,
        """
        WITH feed AS (SELECT MAX(observed_date) AS latest FROM competitor_prices),
        expected AS (
            SELECT COUNT(DISTINCT (competitor_id, product_id)) AS pairs FROM competitor_prices
        )
        SELECT
            (SELECT COUNT(*) FROM competitor_prices, feed WHERE observed_date = latest)::float
                / NULLIF((SELECT pairs FROM expected), 0) AS feed_coverage,
            (SELECT latest FROM feed) - (SELECT last_week FROM v_business_date) AS feed_lead_days,
            (SELECT COUNT(*) FROM products p LEFT JOIN v_product_snapshot s USING (product_id)
             WHERE s.product_id IS NULL) AS products_without_price,
            (SELECT COUNT(*) FROM v_product_snapshot WHERE list_price <= unit_cost)
                AS priced_below_cost
        """,
    ).iloc[0]
    results = []
    if not pd.isna(checks["feed_coverage"]):  # a company may track no competitors at all
        results += [
            {
                "check": "competitor_feed_coverage",
                "value": float(checks["feed_coverage"]),
                "passed": bool(checks["feed_coverage"] >= MIN_FEED_COVERAGE),
            },
            {
                "check": "competitor_feed_fresh",
                "value": float(checks["feed_lead_days"]),
                "passed": bool(checks["feed_lead_days"] >= 0),
            },
        ]
    results += [
        {
            "check": "every_product_priced",
            "value": float(checks["products_without_price"]),
            "passed": bool(checks["products_without_price"] == 0),
        },
        {
            "check": "no_price_below_cost",
            "value": float(checks["priced_below_cost"]),
            "passed": bool(checks["priced_below_cost"] == 0),
        },
    ]
    return {"passed": all(r["passed"] for r in results), "checks": results}


def detect_competitor_alerts(engine: Engine) -> dict[str, object]:
    """Store an alert for each large competitor move and estimate its weekly revenue effect.

    One rival moving shifts the market average by only its share of the basket, and our sales
    respond with the estimated cross-price elasticity.
    """
    store = PostgresStore(engine)
    moves = store.load("competitor_price_moves")
    latest = store.load("business_date")["last_feed_date"].iloc[0]
    if moves.empty:
        with engine.begin() as connection:
            _remove_outdated_alerts(connection, latest, moves)
        return {"alerts": 0, "needs_review": 0, "estimated_weekly_revenue_impact": 0.0}
    elasticities = store.load("elasticities").set_index("product_id")["cross_elasticity"]
    cross = moves["product_id"].map(elasticities).fillna(0.0)
    share = 1 / moves["competitor_count"].clip(lower=1)
    market_move = (1 + moves["change_pct"]) ** share
    impact = moves["weekly_revenue"].fillna(0) * (market_move**cross - 1)
    size = moves["change_pct"].abs()
    needs_review = (size >= REVIEW_MOVE) | (impact.abs() >= REVIEW_REVENUE)
    severity = np.select([size >= 0.15, needs_review], ["high", "medium"], default="low")
    alerts = moves[["product_id", "competitor_id", "observed_date", "previous_price", "new_price"]]
    alerts = alerts.assign(
        change_pct=moves["change_pct"],
        estimated_weekly_revenue_impact=impact,
        severity=severity,
        needs_review=needs_review,
    )
    with engine.begin() as connection:
        upsert(
            connection,
            "competitor_alerts",
            alerts,
            conflict=["product_id", "competitor_id", "observed_date"],
        )
        _remove_outdated_alerts(connection, latest, moves)
    return {
        "alerts": len(alerts),
        "needs_review": int(needs_review.sum()),
        "estimated_weekly_revenue_impact": float(impact.sum()),
    }


def _remove_outdated_alerts(connection: Connection, day: date, moves: pd.DataFrame) -> None:
    """Drop alerts that a corrected feed for the same day no longer supports."""
    connection.execute(
        text(
            """
            DELETE FROM competitor_alerts a
            WHERE a.observed_date = :day AND NOT EXISTS (
                SELECT 1
                FROM unnest(CAST(:products AS int[]), CAST(:competitors AS int[]))
                    AS kept (product_id, competitor_id)
                WHERE (kept.product_id, kept.competitor_id) = (a.product_id, a.competitor_id)
            )
            """
        ),
        {
            "day": day,
            "products": moves["product_id"].tolist(),
            "competitors": moves["competitor_id"].tolist(),
        },
    )


def log_workflow_run(
    engine: Engine, workflow_name: str, execution_key: str, status: str, details: dict
) -> int:
    """Create or update a workflow execution record (one row per execution key)."""
    finished = None if status == "running" else func.now()
    statement = insert(WorkflowRun).values(
        workflow_name=workflow_name,
        execution_key=execution_key,
        status=status,
        details=details,
        finished_at=finished,
    )
    # Messages can arrive out of order: a late "running" must not reopen a finished run.
    late = (statement.excluded.status == "running") & (WorkflowRun.status != "running")
    statement = statement.on_conflict_do_update(
        index_elements=["execution_key"],
        set_={"status": status, "details": details, "finished_at": finished},
        where=~late,
    ).returning(WorkflowRun.workflow_run_id)
    existing = select(WorkflowRun.workflow_run_id).where(WorkflowRun.execution_key == execution_key)
    with engine.begin() as connection:
        updated = connection.execute(statement).scalar_one_or_none()
        return updated or connection.execute(existing).scalar_one()
