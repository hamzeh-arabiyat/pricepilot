"""Generate, store and approve pricing recommendations. No real price is ever changed."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date

import pandas as pd
from sqlalchemy import Connection, Engine, insert, select, text, update

from pricepilot.data.ingest import upsert
from pricepilot.database.models import PricingRecommendation, RecommendationHistory
from pricepilot.optimization import PricingPolicy, optimize_prices
from pricepilot.optimization.engine import ENGINE_VERSION
from pricepilot.services.store import PostgresStore, load_optimizer_inputs

logger = logging.getLogger(__name__)

_STORED = [
    c.name
    for c in PricingRecommendation.__table__.columns
    if c.name not in {"recommendation_id", "created_at", "approved_price", "effective_date"}
]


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
    store = PostgresStore(engine)
    dates = store.load("business_date").iloc[0]
    inputs = load_optimizer_inputs(store, policy.horizon_weeks)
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
    engine: Engine, recommendation_id: int, approve: bool, actor: str, note: str | None = None
) -> dict[str, object]:
    """Record a human decision and append it to the audit trail.

    Approving an item that was escalated for manual review requires a written reason.
    """
    target = "approved" if approve else "rejected"
    with engine.begin() as connection:
        row = connection.execute(
            select(PricingRecommendation.status, PricingRecommendation.action)
            .where(PricingRecommendation.recommendation_id == recommendation_id)
            .with_for_update()
        ).one_or_none()
        if row is None:
            raise RecommendationNotFoundError(f"recommendation {recommendation_id} not found")
        if row.status != "pending":
            raise InvalidTransitionError(f"recommendation is already {row.status}")
        if approve and row.action == "manual_review" and not (note or "").strip():
            raise InvalidTransitionError("approving a manual-review item requires a note")
        connection.execute(
            update(PricingRecommendation)
            .where(PricingRecommendation.recommendation_id == recommendation_id)
            .values(status=target)
        )
        connection.execute(
            insert(RecommendationHistory),
            [_event(recommendation_id, "pending", target, actor, note)],
        )
    return {"recommendation_id": recommendation_id, "status": target, "actor": actor, "note": note}
