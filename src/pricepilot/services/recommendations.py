"""Generate, store and approve pricing recommendations. No real price is ever changed."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date

from sqlalchemy import Engine, insert, select, text, update

from pricepilot.data.ingest import upsert
from pricepilot.database.models import PricingRecommendation, RecommendationHistory
from pricepilot.optimization import PricingPolicy, optimize_prices
from pricepilot.optimization.engine import ENGINE_VERSION
from pricepilot.services.store import PostgresStore, latest_run, load_optimizer_inputs

logger = logging.getLogger(__name__)

_STORED = [
    c.name
    for c in PricingRecommendation.__table__.columns
    if c.name not in {"recommendation_id", "created_at"}
]


class RecommendationNotFoundError(LookupError):
    """No recommendation has this id."""


class InvalidTransitionError(ValueError):
    """The recommendation cannot move to the requested status."""


def batch_key(policy: PricingPolicy, as_of: date, feed_date: date, run_ids: list[int]) -> str:
    """Identical inputs and policy give the same key, so a retried workflow is a no-op."""
    raw = f"v{ENGINE_VERSION}|{policy.model_dump_json()}|{as_of}|{feed_date}|{run_ids}"
    return f"{as_of}-{hashlib.sha256(raw.encode()).hexdigest()[:16]}"


def generate_recommendations(
    engine: Engine, policy: PricingPolicy | None = None, actor: str = "system"
) -> dict[str, object]:
    """Optimize every product and store the batch. Repeating a request returns the same batch."""
    policy = policy or PricingPolicy()
    store = PostgresStore(engine)
    dates = store.load("business_date").iloc[0]
    runs = [latest_run(store, kind) for kind in ("forecast", "elasticity")]
    if None in runs:
        raise RuntimeError("models have not been trained yet; run `pricepilot train`")
    key = batch_key(
        policy,
        dates["as_of_date"],
        dates["last_feed_date"],
        [int(r["model_run_id"]) for r in runs],
    )
    with engine.connect() as connection:
        existing = connection.execute(
            select(PricingRecommendation.recommendation_id).where(
                PricingRecommendation.batch_key == key
            )
        ).all()
    if existing:
        return _summary(engine, key, created=False)

    result = optimize_prices(load_optimizer_inputs(store, policy.horizon_weeks), policy)
    rows = result.assign(
        batch_key=key,
        as_of_date=dates["as_of_date"],
        objective=policy.objective.value,
        binding_constraints=[json.dumps(b) for b in result["binding_constraints"]],
    )[_STORED]
    money = ["current_price", "recommended_price", "unit_cost", "variable_cost"]
    rows[money] = rows[money].round(2)

    with engine.begin() as connection:
        connection.execute(  # one writer at a time, so two requests cannot both supersede
            text("SELECT pg_advisory_xact_lock(hashtext('pricing_recommendations'))")
        )
        superseded = connection.execute(
            update(PricingRecommendation)
            .where(
                PricingRecommendation.status == "pending", PricingRecommendation.batch_key != key
            )
            .values(status="superseded")
            .returning(PricingRecommendation.recommendation_id)
        ).scalars()
        history = [
            _event(i, "pending", "superseded", actor, f"Replaced by {key}") for i in superseded
        ]
        upsert(connection, "pricing_recommendations", rows, conflict=["batch_key", "product_id"])
        created = connection.execute(
            select(PricingRecommendation.recommendation_id, PricingRecommendation.status).where(
                PricingRecommendation.batch_key == key
            )
        ).all()
        history += [_event(i, None, status, actor, "Generated") for i, status in created]
        connection.execute(insert(RecommendationHistory), history)
    logger.info("recommendations stored", extra={"batch_key": key, "count": len(rows)})
    return _summary(engine, key, created=True)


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
