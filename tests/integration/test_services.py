"""Store, snapshot, segmentation, monitoring and scenario services."""

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from pricepilot.analytics.metrics import overview, recommendation_totals
from pricepilot.analytics.segmentation import SEGMENTS, segment_products, segment_summary
from pricepilot.data.ingest import upsert
from pricepilot.database.queries import read_sql
from pricepilot.services import monitoring
from pricepilot.services.monitoring import check_data_quality
from pricepilot.services.scenarios import ScenarioRequest, price_curve, simulate_scenario
from pricepilot.services.store import (
    DatasetNotFoundError,
    PostgresStore,
    SnapshotStore,
    dataset_sql,
    export_snapshot,
    load_optimizer_inputs,
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def snapshot(store, tmp_path_factory) -> SnapshotStore:
    directory = tmp_path_factory.mktemp("export") / "snapshot"
    export_snapshot(store, directory)
    return SnapshotStore(directory)


@pytest.fixture(scope="module")
def inputs(store) -> pd.DataFrame:
    return load_optimizer_inputs(store)


@pytest.mark.parametrize("name", sorted(dataset_sql()))
def test_snapshot_returns_the_same_data_as_the_database(store, snapshot, name: str) -> None:
    live, saved = store.load(name), snapshot.load(name)
    assert list(saved.columns) == list(live.columns)
    assert len(saved) == len(live)
    numeric = live.select_dtypes("number").columns
    np.testing.assert_allclose(saved[numeric], live[numeric], equal_nan=True)


def test_snapshot_contains_no_ground_truth(snapshot) -> None:
    metrics = " ".join(str(m) for m in snapshot.load("model_runs")["parameters"])
    assert "true_elasticity" not in metrics
    files = {p.name for p in snapshot.directory.iterdir()}
    assert files == {f"{n}.parquet" for n in dataset_sql()} | {"manifest.json"}


def test_stores_only_serve_allowlisted_datasets(store, snapshot, tmp_path) -> None:
    for source in (store, snapshot):
        with pytest.raises(DatasetNotFoundError):
            source.load("products; DROP TABLE products")
    with pytest.raises(FileNotFoundError):
        SnapshotStore(tmp_path)


def test_overview_ratios_are_consistent(store) -> None:
    metrics = overview(store)["metrics"]
    revenue, units = metrics["revenue"]["value"], metrics["units"]["value"]
    assert metrics["avg_selling_price"]["value"] == pytest.approx(revenue / units)
    assert metrics["gross_margin_pct"]["comparison_unit"] == "points"


def test_recommendation_totals_exclude_manual_review(store) -> None:
    frame = store.load("recommendations")
    totals = recommendation_totals(frame)
    assert sum(totals[a] for a in ("increase", "decrease", "maintain", "manual_review")) == 60
    review = frame["action"] == "manual_review"
    assert totals["profit_impact"] == pytest.approx(frame.loc[~review, "profit_impact"].sum())


def test_segments_follow_the_three_traits(store) -> None:
    segments = segment_products(store)
    assert len(segments) == 60
    for row in segments.itertuples():
        traits = (row.high_margin, row.high_volume, row.price_sensitive)
        assert row.segment == SEGMENTS[traits][0]
    summary = segment_summary(segments)
    assert summary["products"].sum() == 60
    assert summary["revenue"].sum() == pytest.approx(segments["revenue_13w"].sum())


def test_data_quality_blocks_a_stale_feed(trained) -> None:
    assert check_data_quality(trained)["passed"]
    recent = "WHERE observed_date >= (SELECT last_week FROM v_business_date)"
    rows = read_sql(trained, f"SELECT * FROM competitor_prices {recent}")
    with trained.begin() as connection:
        connection.execute(text(f"DELETE FROM competitor_prices {recent}"))
    try:
        report = check_data_quality(trained)
    finally:
        with trained.begin() as connection:
            upsert(connection, "competitor_prices", rows)
    assert not report["passed"]
    failed = [c["check"] for c in report["checks"] if not c["passed"]]
    assert failed == ["competitor_feed_fresh"]


def test_neutral_scenario_changes_nothing(inputs) -> None:
    result = simulate_scenario(inputs, ScenarioRequest())
    assert result.scenario == result.baseline
    assert result.reoptimized.contribution >= result.baseline.contribution


@pytest.mark.parametrize(
    ("shock", "direction"),
    [
        ({"cost_change": 0.15}, -1),
        ({"competitor_change": -0.10}, -1),
        ({"competitor_change": 0.10}, 1),
        ({"demand_change": -0.20}, -1),
    ],
)
def test_shocks_move_contribution_the_expected_way(inputs, shock, direction) -> None:
    result = simulate_scenario(inputs, ScenarioRequest(**shock))
    change = result.scenario.contribution - result.baseline.contribution
    assert np.sign(change) == direction


def test_price_increase_sells_fewer_units(inputs) -> None:
    result = simulate_scenario(inputs, ScenarioRequest(price_change=0.10))
    assert result.scenario.units < result.baseline.units


def test_stock_limits_scenario_sales(inputs) -> None:
    result = simulate_scenario(inputs, ScenarioRequest(inventory_change=-1.0))
    assert result.scenario.units == 0


def test_price_curve(inputs) -> None:
    product = inputs[inputs["product_id"] == 1]
    curve = price_curve(product)
    assert curve["units"].is_monotonic_decreasing
    assert (curve["units_low"] <= curve["units_high"]).all()
    assert curve["supported"].any()
    assert not curve["supported"].all()


def test_snapshot_export_replaces_an_earlier_one(store, tmp_path) -> None:
    (tmp_path / "retired_dataset.parquet").write_bytes(b"old")
    export_snapshot(store, tmp_path)
    export_snapshot(store, tmp_path)
    assert {path.stem for path in tmp_path.glob("*.parquet")} == set(dataset_sql())


def test_a_rival_moves_the_market_only_by_its_share(trained) -> None:
    """Five rivals, one cuts 20%: the average falls by about a fifth of that."""
    store = PostgresStore(trained)
    monitoring.detect_competitor_alerts(trained)
    moves = store.load("competitor_price_moves")
    alerts = store.load("competitor_alerts")
    if moves.empty:
        pytest.skip("this market has no large move in the latest feed")
    cross = store.load("elasticities").set_index("product_id")["cross_elasticity"]
    merged = moves.merge(alerts, on=["product_id", "competitor_id"], suffixes=("", "_alert"))
    share = 1 / merged["competitor_count"]
    effect = (1 + merged["change_pct"]) ** (share * merged["product_id"].map(cross)) - 1
    expected = merged["weekly_revenue"] * effect
    assert merged["estimated_weekly_revenue_impact"].to_numpy() == pytest.approx(
        expected.to_numpy(), abs=0.02
    )


def test_reference_price_restores_the_usual_margin(trained) -> None:
    """The volume floor starts from the price that earns the usual margin, not from today's."""
    inputs = load_optimizer_inputs(PostgresStore(trained))
    expected = inputs["unit_cost"] / (1 - inputs["usual_margin"])
    assert inputs["reference_price"].to_numpy() == pytest.approx(expected.to_numpy())
    assert (inputs["reference_price"] / inputs["current_price"] - 1).abs().max() > 0.01
