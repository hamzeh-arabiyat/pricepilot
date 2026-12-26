"""Drift alarm, accuracy by group and demand ranges, on data with a known answer."""

import numpy as np
import pandas as pd
import pytest

from pricepilot.forecasting.health import accuracy_by, interval_coverage


@pytest.fixture
def holdout() -> pd.DataFrame:
    """2,000 products, 12 weeks, forecast 100 units a week, error with a known spread."""
    rng = np.random.default_rng(3)
    ids = np.arange(1, 2001)
    weeks = pd.date_range("2026-01-05", periods=12, freq="7D")
    grid = pd.MultiIndex.from_product([ids, weeks], names=["product_id", "week_start"])
    frame = grid.to_frame(index=False).assign(forecast_units=100.0)
    luck = np.repeat(rng.normal(0, 0.2, (len(ids), 3)), 4, axis=1).ravel()
    return frame.assign(actual_units=100 * np.exp(luck))


def test_ranges_hold_their_promise(holdout) -> None:
    coverage = interval_coverage(holdout)["coverage"]
    assert coverage["90%"] == pytest.approx(0.90, abs=0.01)
    assert coverage["50%"] == pytest.approx(0.50, abs=0.02)


def test_accuracy_by_group_finds_the_weak_group(holdout) -> None:
    products = pd.DataFrame({"product_id": np.arange(1, 2001)})
    products["category_name"] = np.where(products["product_id"] <= 1000, "Good", "Bad")
    bad = holdout["product_id"] > 1000
    holdout.loc[bad, "actual_units"] = 50
    result = accuracy_by(holdout, products, "category_name").set_index("category_name")
    assert result.loc["Bad", "wape_4w"] == pytest.approx(1.0)
    assert result.loc["Bad", "bias"] == pytest.approx(1.0)
    assert result.loc["Good", "wape_4w"] < 0.25
    assert result["products"].tolist() == [1000, 1000]
