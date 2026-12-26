"""Generate, store and approve pricing recommendations. No real price is ever changed."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import pandas as pd
from sqlalchemy import Connection, Engine, Row, func, insert, select, text, update

from pricepilot.data.ingest import upsert
from pricepilot.database.models import PricingRecommendation, RecommendationHistory
from pricepilot.database.queries import read_sql
from pricepilot.optimization import PricingPolicy, optimize_prices
from pricepilot.optimization.engine import ENGINE_VERSION
from pricepilot.services.store import PostgresStore, load_optimizer_inputs

logger = logging.getLogger(__name__)

_STORED = [
    c.name
    for c in PricingRecommendation.__table__.columns
    if c.name
    not in {"recommendation_id", "created_at", "activated_at", "approved_price", "effective_date"}
]

# Changes with every import, restore and training run.
_DATA_VERSION = """
SELECT (SELECT COALESCE(MAX(import_id), 0) FROM data_imports WHERE status = 'active') AS active,
       (SELECT COUNT(*) FROM data_imports) AS imports,
       (SELECT COALESCE(MAX(model_run_id), 0) FROM model_runs) AS model_run
"""


class RecommendationNotFoundError(LookupError):
    """No recommendation has this id."""


class InvalidTransitionError(ValueError):
    """The recommendation cannot move to the requested status."""


def batch_key(policy: PricingPolicy, as_of: date, inputs: pd.DataFrame) -> str:
    """Identical inputs and policy give the same key, so a retried workflow is a no-op.

    Every value the optimizer reads is part of the key: a new cost, stock count, competitor
    price or forecast always leads to a new batch.
    """
    ordered = inputs.sort_values("product_id")[sorted(inputs.columns)]
    content = ordered.to_csv(index=False, float_format="%.6g", lineterminator="\n")
    raw = f"v{ENGINE_VERSION}|{policy.model_dump_json()}|{content}"
    return f"{as_of}-{hashlib.sha256(raw.encode()).hexdigest()[:16]}"


def generate_recommendations(
    engine: Engine, policy: PricingPolicy | None = None, actor: str = "system"
) -> dict[str, object]:
    """Optimize every product and store the batch. Repeating a request returns the same batch."""
    policy = policy or PricingPolicy()
    with PostgresStore(engine).consistent() as store:
        dates = store.load("business_date").iloc[0]
        inputs = load_optimizer_inputs(store, policy.horizon_weeks)
        version = store.query(_DATA_VERSION).iloc[0].to_dict()
    key = batch_key(policy, dates["as_of_date"], inputs)
    with engine.begin() as connection:
        _one_writer(connection)
        if _batch_exists(connection, key):
            _make_current(connection, key, actor)
            stored = True
        else:
            stored = False
    if stored:
        return _summary(engine, key, created=False)

    result = optimize_prices(inputs, policy)
    rows = result.assign(
        batch_key=key,
        as_of_date=dates["as_of_date"],
        objective=policy.objective.value,
        binding_constraints=[json.dumps(b) for b in result["binding_constraints"]],
    )[_STORED]
    money = ["current_price", "recommended_price", "unit_cost", "variable_cost"]
    rows[money] = rows[money].round(2)

    with engine.begin() as connection:
        _one_writer(connection)
        # An identical request may have stored the batch while this one was calculating. Its rows,
        # and any decision already made on them, must not be overwritten.
        if read_sql(connection, _DATA_VERSION).iloc[0].to_dict() != version:
            raise InvalidTransitionError("the data changed during the calculation; run it again")
        created = not _batch_exists(connection, key)
        if created:
            upsert(connection, "pricing_recommendations", rows, ["batch_key", "product_id"])
            stored_rows = connection.execute(
                select(PricingRecommendation.recommendation_id, PricingRecommendation.status).where(
                    PricingRecommendation.batch_key == key
                )
            ).all()
            events = [_event(i, None, status, actor, "Generated") for i, status in stored_rows]
            connection.execute(insert(RecommendationHistory), events)
        _make_current(connection, key, actor)
    logger.info("recommendations stored", extra={"batch_key": key, "count": len(rows)})
    return _summary(engine, key, created=created)


def close_pending(connection: Connection, actor: str, note: str) -> int:
    """Close every undecided item, for example because the data behind it has been replaced."""
    _one_writer(connection)
    closed = connection.execute(
        update(PricingRecommendation)
        .where(PricingRecommendation.status == "pending")
        .values(status="superseded")
        .returning(PricingRecommendation.recommendation_id)
    ).scalars()
    events = [_event(i, "pending", "superseded", actor, note) for i in closed]
    if events:
        connection.execute(insert(RecommendationHistory), events)
    return len(events)


def _one_writer(connection: Connection) -> None:
    """Hold a lock until commit, so two requests cannot replace each other's batches."""
    connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('pricing_recommendations'))"))


def _batch_exists(connection: Connection, key: str) -> bool:
    found = select(PricingRecommendation.recommendation_id).where(
        PricingRecommendation.batch_key == key
    )
    return connection.execute(found.limit(1)).first() is not None


def _make_current(connection: Connection, key: str, actor: str) -> None:
    """Open the undecided items of one batch and close those of all others."""
    table = PricingRecommendation
    connection.execute(
        update(table).where(table.batch_key == key).values(activated_at=func.clock_timestamp())
    )
    moves = (
        ("pending", "superseded", table.batch_key != key, f"Replaced by {key}"),
        ("superseded", "pending", table.batch_key == key, "Same inputs and policy again"),
    )
    for before, after, which, note in moves:
        changed = connection.execute(
            update(table)
            .where(table.status == before, which)
            .values(status=after)
            .returning(table.recommendation_id)
        ).scalars()
        events = [_event(i, before, after, actor, note) for i in changed]
        if events:
            connection.execute(insert(RecommendationHistory), events)


def _event(rec_id: int, before: str | None, after: str, actor: str, note: str | None) -> dict:
    return {
        "recommendation_id": rec_id,
        "from_status": before,
        "to_status": after,
        "actor": actor,
        "note": note,
    }


def _summary(engine: Engine, key: str, created: bool) -> dict[str, object]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT action, COUNT(*) AS n, SUM(profit_impact) AS impact "
                "FROM pricing_recommendations WHERE batch_key = :key GROUP BY action"
            ),
            {"key": key},
        ).all()
    actionable = ("increase", "decrease")
    return {
        "batch_key": key,
        "created": created,
        "counts": {r.action: r.n for r in rows},
        "projected_profit_impact": float(sum(r.impact for r in rows if r.action in actionable)),
    }


def decide(
    engine: Engine,
    recommendation_id: int,
    approve: bool,
    actor: str,
    note: str | None = None,
    approved_price: float | None = None,
    effective_date: date | None = None,
) -> dict[str, object]:
    """Record one human decision and append it to the audit trail.

    Args:
        approved_price: The reviewer's price if it differs from the recommended one.
        effective_date: First day of the new price. Default: the date the batch is for.

    Approving an item that was escalated for manual review requires a written reason, and no
    price below the cost of serving the customer can be approved.
    """
    with engine.begin() as connection:
        rows = _undecided(connection, [recommendation_id])
        return _record(connection, rows[0], approve, actor, note, approved_price, effective_date)


def decide_many(
    engine: Engine,
    recommendation_ids: Sequence[int],
    approve: bool,
    actor: str,
    note: str | None = None,
    effective_date: date | None = None,
) -> list[dict[str, object]]:
    """Record the same decision for several items, or for none of them if one is not allowed."""
    with engine.begin() as connection:
        rows = _undecided(connection, sorted(set(recommendation_ids)))
        if approve and any(row.action == "manual_review" for row in rows):
            raise InvalidTransitionError("manual-review items must be approved one at a time")
        return [
            _record(connection, row, approve, actor, note, None, effective_date) for row in rows
        ]


def _undecided(connection: Connection, ids: list[int]) -> Sequence[Row]:
    """Lock the rows, so two reviewers cannot decide the same item."""
    table = PricingRecommendation.__table__
    query = select(table).where(table.c.recommendation_id.in_(ids)).order_by(table.c[0])
    rows = connection.execute(query.with_for_update()).all()
    missing = set(ids) - {row.recommendation_id for row in rows}
    if missing:
        raise RecommendationNotFoundError(f"recommendation {min(missing)} not found")
    for row in rows:
        if row.status != "pending":
            raise InvalidTransitionError(
                f"recommendation {row.recommendation_id} is already {row.status}"
            )
    return rows


def _record(
    connection: Connection,
    row: Row,
    approve: bool,
    actor: str,
    note: str | None,
    approved_price: float | None,
    effective_date: date | None,
) -> dict[str, object]:
    target = "approved" if approve else "rejected"
    values: dict[str, Any] = {"status": target}
    if approve:
        price = Decimal(str(approved_price or row.recommended_price)).quantize(Decimal("0.01"))
        start = effective_date or row.as_of_date
        if row.action == "manual_review" and not (note or "").strip():
            raise InvalidTransitionError("approving a manual-review item requires a note")
        lowest = float(row.unit_cost + row.variable_cost) / row.price_realization
        # A product sold at a loss may move part of the way up when one step cannot end the loss.
        if float(price) < lowest and price <= row.current_price:
            raise InvalidTransitionError(
                f"${price} does not cover product cost and handling, which need ${lowest:.2f}. "
                "A lower price is accepted only if it raises today's price"
            )
        if start < row.as_of_date:
            raise InvalidTransitionError(f"the price cannot start before {row.as_of_date}")
        values |= {"approved_price": price, "effective_date": start}
    connection.execute(
        update(PricingRecommendation)
        .where(PricingRecommendation.recommendation_id == row.recommendation_id)
        .values(**values)
    )
    if approve and values["approved_price"] != row.recommended_price:
        own_price = f"Price set to ${values['approved_price']} by the reviewer."
        note = f"{note} {own_price}" if note else own_price
    connection.execute(
        insert(RecommendationHistory),
        [_event(row.recommendation_id, "pending", target, actor, note)],
    )
    return {
        "recommendation_id": row.recommendation_id,
        "status": target,
        "actor": actor,
        "note": note,
        "approved_price": float(values["approved_price"]) if approve else None,
        "effective_date": values.get("effective_date"),
    }
