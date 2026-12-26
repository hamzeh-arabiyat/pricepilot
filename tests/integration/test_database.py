"""Schema, ingestion and business SQL against a real PostgreSQL."""

import pandas as pd
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from pricepilot.data.ingest import load_source_tables, upsert
from pricepilot.database.queries import business_queries, read_sql, run_query
from pricepilot.services.pipeline import ForeignDatabaseError, reset_database

pytestmark = pytest.mark.integration


def _counts(engine) -> dict[str, int]:
    names = ["transactions", "transaction_items", "competitor_prices", "data_quality_issues"]
    return {n: int(read_sql(engine, f"SELECT COUNT(*) AS n FROM {n}")["n"].iloc[0]) for n in names}


def test_loading_twice_changes_nothing(engine, tables) -> None:
    before = _counts(engine)
    load_source_tables(engine, tables)
    assert _counts(engine) == before


def test_database_totals_match_the_simulator(engine, market) -> None:
    units = read_sql(engine, "SELECT SUM(quantity) AS units FROM transaction_items")
    assert units["units"].iloc[0] == market.sales.sum()


def test_upsert_deduplicates_within_a_batch(engine) -> None:
    quote = read_sql(engine, "SELECT * FROM competitor_prices LIMIT 1").iloc[0]
    row = {
        "competitor_id": quote["competitor_id"],
        "product_id": quote["product_id"],
        "observed_date": quote["observed_date"],
    }
    original = float(quote["price"])
    batch = pd.DataFrame([row | {"price": 1.23}, row | {"price": original}])
    with engine.begin() as connection:
        upsert(connection, "competitor_prices", batch)
    stored = read_sql(
        engine,
        "SELECT price FROM competitor_prices WHERE competitor_id = :competitor_id "
        "AND product_id = :product_id AND observed_date = :observed_date",
        row,
    )
    assert stored["price"].tolist() == [original]  # the last row for a key wins


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO products (product_id, sku, product_name, category_id, supplier_id, "
        "brand_tier, launch_date, variable_cost) "
        "VALUES (99999, 'ZZZ-0001', 'x', 777, 1, 'Standard', '2025-01-01', 1)",
        "UPDATE product_prices SET list_price = -5",
        "UPDATE transaction_items SET quantity = 0",
        "UPDATE products SET sku = 'SAME'",
    ],
    ids=["orphan category", "negative price", "zero quantity", "duplicate sku"],
)
def test_constraints_reject_bad_rows(engine, statement: str) -> None:
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text(statement))


def test_audit_trail_cannot_be_rewritten(trained) -> None:
    for statement in (
        "UPDATE recommendation_history SET actor = 'someone else'",
        "DELETE FROM recommendation_history",
    ):
        with pytest.raises(DBAPIError, match="append-only"), trained.begin() as connection:
            connection.execute(text(statement))


def test_reset_refuses_a_database_it_does_not_own(engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE payroll (id int)"))
    try:
        with pytest.raises(ForeignDatabaseError, match="payroll"):
            reset_database(engine)
        assert "transactions" in inspect(engine).get_table_names()
    finally:
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE payroll"))


def test_there_are_enough_documented_queries() -> None:
    queries = business_queries()
    assert len(queries) >= 15
    assert all(q.question.endswith("?") for q in queries.values())


@pytest.mark.parametrize("name", sorted(business_queries()))
def test_business_query_runs(engine, name: str) -> None:
    frame = run_query(engine, name)
    assert len(frame.columns) >= 3
    may_be_empty = {
        "competitor_price_moves",
        "cost_passthrough_gaps",
        "new_product_ramp",
        "recommendation_performance",  # needs four weeks of sales after an approval
    }
    if name not in may_be_empty:
        assert not frame.empty


def test_price_volume_mix_explains_the_whole_revenue_change(engine) -> None:
    pvm = run_query(engine, "price_volume_mix")
    effects = [c for c in pvm.columns if c.endswith("_effect")]
    change = pvm["revenue_current"] - pvm["revenue_prior"]
    pd.testing.assert_series_equal(pvm[effects].sum(axis=1), change, check_names=False, atol=0.05)


def test_volume_effect_is_the_company_volume_effect(engine) -> None:
    """Regression: mix between categories was once reported as volume."""
    sold = read_sql(
        engine,
        """
        SELECT product_id,
               SUM(units) FILTER (WHERE week_start > last_week - 91) AS q1,
               SUM(units) FILTER (WHERE week_start <= last_week - 364) AS q0,
               SUM(revenue) FILTER (WHERE week_start <= last_week - 364) AS r0
        FROM mv_product_week, v_business_date
        WHERE week_start >= last_week - 448
        GROUP BY product_id
        """,
    ).astype(float)
    both = sold[(sold["q0"] > 0) & (sold["q1"] > 0)]
    growth = both["q1"].sum() / both["q0"].sum() - 1
    volume = run_query(engine, "price_volume_mix")["volume_effect"].astype(float).sum()
    assert volume == pytest.approx(growth * both["r0"].sum(), abs=0.5)


def test_margin_bridge_explains_the_whole_margin_change(engine) -> None:
    bridge = run_query(engine, "margin_bridge")
    effects = bridge[["price_effect_pp", "cost_effect_pp", "mix_effect_pp"]].to_numpy().sum()
    change = bridge["total_margin_current_pct"].iloc[0] - bridge["total_margin_prior_pct"].iloc[0]
    assert effects == pytest.approx(100 * change, abs=1e-6)


def test_category_totals_agree_with_the_overview(engine) -> None:
    categories = run_query(engine, "category_profitability")
    periods = run_query(engine, "period_comparison").set_index("period")
    assert categories["revenue"].sum() == pytest.approx(periods.loc["current", "revenue"])
    assert categories["contribution_share"].sum() == pytest.approx(1)


def test_abc_classes_cover_revenue_in_order(engine) -> None:
    abc = run_query(engine, "abc_analysis").sort_values("cumulative_share")
    assert abc["cumulative_share"].iloc[-1] == pytest.approx(1)
    assert abc["abc_class"].is_monotonic_increasing
    assert set(abc["abc_class"]) == {"A", "B", "C"}
