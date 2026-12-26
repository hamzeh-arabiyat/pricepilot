"""Batches, approvals and their audit trail, also when two people act at the same time."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pandas as pd
import pytest
from sqlalchemy import text

from pricepilot.analytics.metrics import approval_totals
from pricepilot.database.queries import read_sql
from pricepilot.optimization import optimize_prices
from pricepilot.optimization.policy import PricingPolicy
from pricepilot.reporting.workbook import approved_price_list
from pricepilot.services.monitoring import log_workflow_run
from pricepilot.services.recommendations import (
    InvalidTransitionError,
    RecommendationNotFoundError,
    decide,
    decide_many,
    generate_recommendations,
)
from pricepilot.services.store import PostgresStore, load_optimizer_inputs

pytestmark = pytest.mark.integration


@pytest.fixture
def batch(trained, store, request) -> pd.DataFrame:
    """A new batch for each test: a tiny policy change makes the inputs differ."""
    seed = sum(map(ord, request.node.name))
    policy = PricingPolicy(
        risk_aversion=0.2 + seed / 1e6, min_probability_of_gain=0.55, min_gain_dollars=1
    )
    generate_recommendations(trained, policy, actor="test")
    return store.load("recommendations")


def waiting(frame: pd.DataFrame, *actions: str) -> pd.DataFrame:
    return frame[(frame["status"] == "pending") & frame["action"].isin(actions)]


def events(store, recommendation_id: int) -> list[tuple]:
    sql = (
        "SELECT from_status, to_status, note FROM recommendation_history "
        "WHERE recommendation_id = :id ORDER BY history_id"
    )
    frame = read_sql(store.engine, sql, {"id": int(recommendation_id)})
    rows = frame.itertuples(index=False, name=None)
    return [tuple(None if pd.isna(v) else v for v in row) for row in rows]


def test_approval_records_price_date_and_reason(trained, store, batch) -> None:
    item = waiting(batch, "increase", "decrease").iloc[0]
    start = item["as_of_date"] + timedelta(days=7)
    own = round(item["current_price"] * 1.01, 2)
    done = decide(trained, item["recommendation_id"].item(), True, "ana", "Rounded", own, start)
    assert (done["approved_price"], done["effective_date"]) == (own, start)
    assert f"Price set to ${own}" in events(store, item["recommendation_id"])[-1][2]
    prices = approved_price_list(store)
    assert prices[["sku", "new_price"]].to_numpy().tolist() == [[item["sku"], own]]


def test_default_approval_uses_the_recommended_price(trained, store, batch) -> None:
    item = waiting(batch, "increase", "decrease").iloc[0]
    done = decide(trained, item["recommendation_id"].item(), True, "ana")
    assert done["approved_price"] == item["recommended_price"]
    assert done["effective_date"] == item["as_of_date"]
    totals = approval_totals(store.load("recommendations"))
    assert totals["approved"] == 1
    assert totals["profit_impact"] == pytest.approx(item["profit_impact"])


def test_a_loss_making_product_may_move_part_of_the_way_up(trained, store, batch) -> None:
    """One 10% step cannot end the loss here. Refusing it would keep the larger loss."""
    item = waiting(batch, "manual_review").iloc[0]
    number, today = item["recommendation_id"].item(), float(item["current_price"])
    with trained.begin() as connection:
        connection.execute(
            text(
                "UPDATE pricing_recommendations SET unit_cost = current_price * 1.5 "
                "WHERE recommendation_id = :id"
            ),
            {"id": number},
        )
    for price in (today, round(today * 0.95, 2)):
        with pytest.raises(InvalidTransitionError, match="does not cover product cost"):
            decide(trained, number, True, "ana", "Hold", price)
    step = round(today * 1.08, 2)
    with pytest.raises(InvalidTransitionError, match="requires a note"):
        decide(trained, number, True, "ana", None, step)
    assert decide(trained, number, True, "ana", "First step", step)["approved_price"] == step


@pytest.mark.parametrize("problem", ["below cost", "too early"])
def test_impossible_approvals_are_refused(trained, store, batch, problem) -> None:
    item = waiting(batch, "increase", "decrease").iloc[0]
    price = item["unit_cost"] * 0.9 if problem == "below cost" else None
    start = item["as_of_date"] - timedelta(days=1) if problem == "too early" else None
    with pytest.raises(InvalidTransitionError):
        decide(trained, item["recommendation_id"].item(), True, "ana", None, price, start)
    assert len(events(store, item["recommendation_id"])) == 1


def test_bulk_approval_is_all_or_nothing(trained, store, batch) -> None:
    changes = waiting(batch, "increase", "decrease")["recommendation_id"].tolist()
    review = waiting(batch, "manual_review")["recommendation_id"].tolist()
    assert len(changes) >= 2
    assert review
    with pytest.raises(InvalidTransitionError, match="one at a time"):
        decide_many(trained, [*changes, review[0]], True, "ana")
    with pytest.raises(RecommendationNotFoundError):
        decide_many(trained, [*changes, 2_000_000_000], True, "ana")
    assert (store.load("recommendations")["status"] == "approved").sum() == 0
    assert len(decide_many(trained, changes, True, "ana", "Weekly round")) == len(changes)
    assert (store.load("recommendations")["status"] == "approved").sum() == len(changes)


def test_approving_only_increases_shows_the_lost_volume(batch) -> None:
    raised = batch["action"] == "increase"
    chosen = batch.assign(
        status=batch["status"].where(~raised, "approved"),
        approved_price=batch["recommended_price"].where(raised),
    )
    assert approval_totals(chosen)["volume_change_pct"] < 0
    assert approval_totals(batch)["volume_change_pct"] == 0


def test_returning_to_earlier_inputs_reopens_that_batch(trained, store, batch) -> None:
    """A, then B, then A again must show batch A with its decisions intact."""
    first = batch["batch_key"].iloc[0]
    kept = waiting(batch, "increase", "decrease").iloc[0]
    left = waiting(batch, "manual_review").iloc[0]["recommendation_id"]
    decide(trained, kept["recommendation_id"].item(), True, "ana")
    again = PricingPolicy(
        risk_aversion=0.2 + sum(map(ord, "test_returning_to_earlier_inputs_reopens_that_batch"))
        / 1e6, min_probability_of_gain=0.55, min_gain_dollars=1,
    )  # fmt: skip
    other = generate_recommendations(trained, PricingPolicy(risk_aversion=0.9), "test")
    assert store.load("recommendations")["batch_key"].iloc[0] == other["batch_key"] != first
    back = generate_recommendations(trained, again, "test")
    assert (back["batch_key"], back["created"]) == (first, False)
    current = store.load("recommendations").set_index("recommendation_id")
    assert (current["batch_key"] == first).all()
    assert current.loc[kept["recommendation_id"], "status"] == "approved"
    assert current.loc[left, "status"] == "pending"
    moves = [(a, b) for a, b, _ in events(store, left)]
    assert moves == [(None, "pending"), ("pending", "superseded"), ("superseded", "pending")]


def test_only_one_batch_is_ever_open(trained, batch) -> None:
    generate_recommendations(trained, PricingPolicy(risk_aversion=0.8), "test")
    sql = "SELECT DISTINCT batch_key FROM pricing_recommendations WHERE status = 'pending'"
    assert len(read_sql(trained, sql)) == 1


def test_simultaneous_requests_store_one_batch(trained) -> None:
    policy = PricingPolicy(risk_aversion=0.654321)
    with ThreadPoolExecutor(4) as pool:
        results = list(
            pool.map(lambda _: generate_recommendations(trained, policy, "test"), range(4))
        )
    assert sorted(r["created"] for r in results) == [False, False, False, True]
    key = {"key": results[0]["batch_key"]}
    sql = (
        "SELECT COUNT(*) AS rows, COUNT(DISTINCT product_id) AS products "
        "FROM pricing_recommendations WHERE batch_key = :key"
    )
    assert read_sql(trained, sql, key).iloc[0].tolist() == [60, 60]
    generated = (
        "SELECT COUNT(*) AS n FROM recommendation_history JOIN pricing_recommendations "
        "USING (recommendation_id) WHERE batch_key = :key AND from_status IS NULL"
    )
    assert read_sql(trained, generated, key)["n"].iloc[0] == 60


def test_only_one_of_two_simultaneous_decisions_counts(trained, store, batch) -> None:
    item = waiting(batch, "increase", "decrease").iloc[0]["recommendation_id"].item()

    def attempt(approve: bool) -> bool:
        try:
            decide(trained, item, approve, "ana" if approve else "ben")
        except InvalidTransitionError:
            return False
        return True

    with ThreadPoolExecutor(8) as pool:
        won = list(pool.map(attempt, [True, False] * 8))
    assert sum(won) == 1
    assert len(events(store, item)) == 2


def test_a_decision_survives_a_repeated_request(trained, store, batch) -> None:
    """Regression: repeating a request once overwrote the approval."""
    item = waiting(batch, "increase", "decrease").iloc[0]["recommendation_id"].item()
    decide(trained, item, True, "ana")
    policy = PricingPolicy(
        risk_aversion=0.2
        + sum(map(ord, "test_a_decision_survives_a_repeated_request")) / 1e6,
        min_probability_of_gain=0.55, min_gain_dollars=1,
    )  # fmt: skip
    assert generate_recommendations(trained, policy, "test")["created"] is False
    frame = store.load("recommendations").set_index("recommendation_id")
    assert frame.loc[item, "status"] == "approved"


def test_a_new_cost_always_leads_to_a_new_batch(trained, store) -> None:
    policy = PricingPolicy(risk_aversion=0.31)
    before = generate_recommendations(trained, policy, "test")["batch_key"]
    product = int(load_optimizer_inputs(store)["product_id"].iloc[0])
    change = text(
        "UPDATE product_prices SET unit_cost = unit_cost * :factor WHERE product_id = :id "
        "AND week_start = (SELECT MAX(week_start) FROM product_prices WHERE product_id = :id)"
    )
    refresh = text("REFRESH MATERIALIZED VIEW mv_product_week")
    try:
        with trained.begin() as connection:
            connection.execute(change, {"factor": 1.05, "id": product})
            connection.execute(refresh)
        assert generate_recommendations(trained, policy, "test")["batch_key"] != before
    finally:
        with trained.begin() as connection:
            connection.execute(change, {"factor": 1 / 1.05, "id": product})
            connection.execute(refresh)


def test_data_replaced_during_the_calculation_is_noticed(trained, monkeypatch) -> None:
    """Recommendations from outdated data must never be stored as current."""
    from pricepilot.services import recommendations

    def slow(inputs, policy):
        result = optimize_prices(inputs, policy)
        with trained.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO model_runs (model_type, model_name, trained_through, created_at) "
                    "SELECT 'forecast', 'late arrival', trained_through, '2000-01-01' "
                    "FROM model_runs LIMIT 1"
                )
            )
        return result

    monkeypatch.setattr(recommendations, "optimize_prices", slow)
    before = read_sql(trained, "SELECT COUNT(*) AS n FROM pricing_recommendations")["n"].iloc[0]
    policy = PricingPolicy(max_increase=0.041)
    with pytest.raises(InvalidTransitionError, match="data changed"):
        generate_recommendations(trained, policy)
    after = read_sql(trained, "SELECT COUNT(*) AS n FROM pricing_recommendations")["n"].iloc[0]
    assert after == before
    with trained.begin() as connection:
        connection.execute(text("DELETE FROM model_runs WHERE model_name = 'late arrival'"))


def test_consistent_reads_ignore_later_changes(trained) -> None:
    count = "SELECT COUNT(*) AS n FROM workflow_runs"
    with PostgresStore(trained).consistent() as store:
        first = store.query(count)["n"].iloc[0]
        log_workflow_run(trained, "consistency", "consistency-1", "success", {})
        assert store.query(count)["n"].iloc[0] == first
    assert read_sql(trained, count)["n"].iloc[0] == first + 1
