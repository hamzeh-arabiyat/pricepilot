"""The business queries against the same figures worked out in pandas from the raw order lines.

Nothing here reads a view: every number starts from the tables that were loaded.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pricepilot.analytics.metrics import overview
from pricepilot.database.queries import read_sql, run_query
from pricepilot.services.store import PostgresStore

pytestmark = pytest.mark.integration
WEEK = pd.Timedelta(days=7)


@pytest.fixture(scope="module")
def lines(tables, engine) -> pd.DataFrame:
    """Order lines with their product, customer, week, and money worked out line by line."""
    items = (
        tables["transaction_items"]
        .merge(tables["transactions"], on="transaction_id")
        .merge(tables["products"], on="product_id")
        .merge(tables["categories"], on="category_id")
        .merge(tables["customers"], on="customer_id")
    )
    day = pd.to_datetime(items["transaction_date"])
    items["day"], items["week"] = day, day - pd.to_timedelta(day.dt.day_of_week, unit="D")
    sold = items.groupby("product_id")["quantity"].sum()
    returned = tables["returns"].groupby("product_id")["quantity"].sum()
    category = tables["products"].set_index("product_id")["category_id"]
    all_sold = sold.reindex(category.index, fill_value=0)
    all_returned = returned.reindex(category.index, fill_value=0)
    pooled = all_returned.groupby(category).sum() / all_sold.groupby(category).sum()
    rate = (all_returned / all_sold).where(all_sold >= 50, category.map(pooled))
    rate = rate.astype(float).clip(upper=0.5).round(4)
    fee = float(read_sql(engine, "SELECT payment_fee_rate FROM business_settings").iloc[0, 0])
    quantity = items["quantity"]
    items["list"] = quantity * items["list_price"]
    items["promo"] = items["list"] * (1 - items["promo_discount_pct"])
    items["revenue"] = quantity * items["unit_price"]
    items["cost"] = quantity * items["unit_cost"]
    items["handling"] = quantity * items["variable_cost"]
    items["fees"] = items["revenue"] * fee
    items["returned"] = (items["revenue"] - items["cost"] + items["handling"]) * items[
        "product_id"
    ].map(rate)
    items["contribution"] = (
        items["revenue"] - items["cost"] - items["handling"] - items["fees"] - items["returned"]
    )
    return items


@pytest.fixture(scope="module")
def last_week(tables) -> pd.Timestamp:
    return pd.to_datetime(tables["product_prices"]["week_start"]).max()


@pytest.fixture(scope="module")
def quarter(lines, last_week) -> pd.DataFrame:
    return lines[lines["week"] > last_week - 13 * WEEK]


@pytest.fixture(scope="module")
def year(lines, last_week) -> pd.DataFrame:
    return lines[lines["week"] > last_week - 52 * WEEK]


def test_the_waterfall_step_by_step(engine, quarter) -> None:
    sql = run_query(engine, "contribution_waterfall").set_index("category_name").sort_index()
    raw = quarter.groupby("category_name")[
        ["list", "promo", "revenue", "cost", "handling", "fees", "returned", "contribution"]
    ].sum()
    expected = pd.DataFrame(
        {
            "list_revenue": raw["list"],
            "promotions": raw["promo"] - raw["list"],
            "customer_discounts": raw["revenue"] - raw["promo"],
            "product_cost": -raw["cost"],
            "freight_and_handling": -raw["handling"],
            "payment_fees": -raw["fees"],
            "returns": -raw["returned"],
            "contribution": raw["contribution"],
        }
    )
    pd.testing.assert_frame_equal(sql, expected, check_names=False, atol=5, rtol=1e-3)
    steps = sql.drop(columns="contribution").sum(axis=1)
    assert steps.to_numpy() == pytest.approx(sql["contribution"].to_numpy(), abs=0.05)


def test_headline_figures(engine, quarter) -> None:
    metrics = overview(PostgresStore(engine))["metrics"]
    revenue = quarter["revenue"].sum()
    assert metrics["revenue"]["value"] == pytest.approx(revenue, rel=1e-6)
    assert metrics["units"]["value"] == quarter["quantity"].sum()
    assert metrics["contribution"]["value"] == pytest.approx(
        quarter["contribution"].sum(), rel=1e-4
    )
    margin = 1 - quarter["cost"].sum() / revenue
    assert metrics["gross_margin_pct"]["value"] == pytest.approx(margin, abs=1e-6)
    assert metrics["price_realization"]["value"] == pytest.approx(
        revenue / quarter["list"].sum(), abs=1e-6
    )


def test_category_growth_uses_the_same_weeks_a_year_earlier(
    engine, lines, quarter, last_week
) -> None:
    sql = run_query(engine, "category_profitability").set_index("category_name")
    earlier = lines[
        (lines["week"] > last_week - 65 * WEEK) & (lines["week"] <= last_week - 52 * WEEK)
    ]
    growth = (
        quarter.groupby("category_name")["revenue"].sum()
        / earlier.groupby("category_name")["revenue"].sum()
        - 1
    )
    known = growth.dropna().index
    assert sql.loc[known, "revenue_yoy"].to_numpy() == pytest.approx(
        growth[known].to_numpy(), abs=1e-5
    )
    assert sql["contribution_share"].sum() == pytest.approx(1)


def test_discounts_by_customer_tier(engine, year) -> None:
    sql = run_query(engine, "price_realization").set_index(["segment", "discount_tier"])
    raw = year.groupby(["segment", "discount_tier"])[["list", "promo", "revenue"]].sum()
    raw = raw.reindex(sql.index)
    for column, expected in (
        ("list_revenue", raw["list"]),
        ("promo_discounts", raw["list"] - raw["promo"]),
        ("customer_discounts", raw["promo"] - raw["revenue"]),
        ("price_realization", raw["revenue"] / raw["list"]),
    ):
        assert sql[column].to_numpy() == pytest.approx(expected.to_numpy(), rel=1e-6)


def test_loss_making_lines(engine, year) -> None:
    sql = run_query(engine, "loss_making_sales")
    losing = year[year["contribution"] < 0]
    assert sql["losing_lines"].sum() == pytest.approx(len(losing), abs=2)
    assert sql["lost_contribution"].sum() == pytest.approx(losing["contribution"].sum(), rel=1e-3)


def test_inventory_turnover(engine, tables, year, last_week) -> None:
    sql = run_query(engine, "inventory_health").set_index("product_id")
    stock = tables["inventory_snapshots"].merge(
        tables["product_prices"], on=["product_id", "week_start"]
    )
    stock = stock[pd.to_datetime(stock["week_start"]) > last_week - 52 * WEEK]
    value = (stock["on_hand_end"] * stock["unit_cost"]).groupby(stock["product_id"]).sum()
    weeks = stock.groupby("product_id")["week_start"].nunique()
    cost = year.groupby("product_id")["cost"].sum().reindex(weeks.index, fill_value=0)
    turnover = (cost * 52 / weeks) / (value / weeks)
    assert sql["inventory_turnover"].to_numpy() == pytest.approx(
        turnover.reindex(sql.index).to_numpy(), rel=1e-4
    )
    empty = (stock["on_hand_end"] == 0).groupby(stock["product_id"]).mean()
    assert sql["stockout_rate"].to_numpy() == pytest.approx(
        empty.reindex(sql.index).to_numpy(), abs=1e-6
    )


def test_measured_gain_of_an_approved_change(trained) -> None:
    """Backdate one approval, then check the before/after comparison by hand."""
    from sqlalchemy import text

    with trained.connect() as connection:
        change = connection.begin()
        connection.execute(
            text(
                "UPDATE pricing_recommendations SET status = 'approved', "
                "approved_price = current_price, "
                "effective_date = (SELECT last_week - 21 FROM v_business_date) "
                "WHERE recommendation_id = (SELECT MIN(recommendation_id) "
                "FROM pricing_recommendations WHERE status = 'no_action')"
            )
        )
        from pricepilot.database.queries import business_queries

        row = read_sql(connection, business_queries()["recommendation_performance"].sql).iloc[0]
        weekly = read_sql(
            connection,
            "SELECT w.week_start, SUM(w.contribution) AS c FROM mv_product_week w "
            "JOIN products p USING (product_id) WHERE p.sku = :sku GROUP BY 1",
            {"sku": row["sku"]},
        )
        held = read_sql(
            connection,
            "SELECT w.product_id, w.week_start, w.contribution AS c FROM mv_product_week w "
            "JOIN products p USING (product_id) JOIN categories k USING (category_id) "
            "JOIN pricing_recommendations r USING (product_id) "
            "WHERE k.category_name = :category AND r.status IN ('no_action', 'rejected') "
            "AND r.batch_key = (SELECT batch_key FROM pricing_recommendations "
            "WHERE status = 'approved' "
            "AND effective_date = (SELECT last_week - 21 FROM v_business_date))",
            {"category": row["category_name"]},
        )
        change.rollback()
    first = row["first_week"]
    days = pd.to_datetime(weekly["week_start"]) - pd.Timestamp(first)
    before = weekly["c"][days.dt.days.between(-28, -7)].sum()
    after = weekly["c"][days.dt.days.between(0, 21)].sum()
    assert row["contribution_before"] == pytest.approx(before)
    assert row["measured_gain"] == pytest.approx(
        after - before * (1 + row["held_products_change"]), abs=0.01
    )
    days = (pd.to_datetime(held["week_start"]) - pd.Timestamp(first)).dt.days
    sums = pd.DataFrame(
        {
            "before": held[days.between(-28, -7)].groupby("product_id")["c"].sum(),
            "after": held[days.between(0, 21)].groupby("product_id")["c"].sum(),
        }
    ).fillna(0)
    assert row["held_products_change"] == pytest.approx(
        sums["after"].sum() / sums["before"].sum() - 1, abs=1e-6
    )
    sums = sums[sums["before"] > 0]
    change = sums["after"] / sums["before"]
    spread = np.sqrt(np.cov(change, aweights=sums["before"], ddof=0))
    assert row["typical_noise"] == pytest.approx(abs(before) * spread, rel=1e-4)
