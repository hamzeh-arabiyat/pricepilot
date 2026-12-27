"""The second-generation forecast: nothing from the future, and sums that add up."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from evaluation.forecast_v2 import study
from evaluation.forecast_v2.diagnosis import DIMENSIONS, attribution, concentration
from evaluation.forecast_v2.features import category_of, columns, line_features
from evaluation.forecast_v2.hierarchy import level_scores, reconcile
from evaluation.forecast_v2.impact import Costs, inventory, stock_outcome
from evaluation.forecast_v2.m5 import Stores
from evaluation.forecast_v2.scoring import compare, naive_scale, score
from evaluation.forecast_v2.smoothing import croston, sba, smoothing, tsb
from evaluation.forecast_v2.uci import WEEK, Sales, mark_lines

from pricepilot.forecasting.direct import (
    DirectForecaster,
    calendar_features,
    demand_pattern,
    history_features,
)

START = pd.Timestamp("2009-12-07")


def raw_lines(weeks: int = 104, products: int = 12, seed: int = 0) -> pd.DataFrame:
    """Order lines in the format of the UCI file, in time order."""
    rng = np.random.default_rng(seed)
    n = weeks * products * 2
    time = START + pd.to_timedelta(np.sort(rng.integers(0, weeks * 7 * 24, n)), unit="h")
    code = rng.integers(0, products, n)
    invoice = np.arange(n) // 3  # three lines each, all with the time of the first
    time = time[invoice * 3]
    return pd.DataFrame(
        {
            "Invoice": [f"{500000 + i}" for i in invoice],
            "StockCode": [f"{10000 + c}" for c in code],
            "Description": np.where(code % 2, "RED MUG", "CHRISTMAS BAUBLE"),
            "Quantity": rng.integers(1, 9, n) * (1 + code),
            "time": time,
            "Price": 1.0 + code,
            "customer": rng.integers(1, 40, n).astype(float),
            "Country": np.where(rng.random(n) < 0.8, "United Kingdom", "France"),
        }
    )


def as_sales(raw: pd.DataFrame, weeks: int = 104) -> Sales:
    lines, counts = mark_lines(raw)
    return Sales(lines[lines["week"] < START + weeks * WEEK].reset_index(drop=True), counts)


def test_a_sale_counts_until_the_day_it_is_cancelled():
    raw = raw_lines(20)
    sale = raw.iloc[100]
    void = sale.copy()
    void["Invoice"], void["Quantity"] = "C900000", -sale["Quantity"]
    void["time"] = sale["time"] + pd.Timedelta(days=10)
    sales = as_sales(pd.concat([raw, void.to_frame().T.astype(raw.dtypes)]).sort_values("time"), 20)

    def seen(when: pd.Timestamp) -> int:
        known = sales.known(when)
        same = known["time"].eq(sale["time"]) & known["StockCode"].eq(sale["StockCode"])
        return int(known.loc[same & known["Quantity"].eq(sale["Quantity"]), "Quantity"].sum())

    before = seen(sale["time"] + pd.Timedelta(days=5))
    assert before - seen(sale["time"] + pd.Timedelta(days=11)) == sale["Quantity"]
    assert sales.ordered.sum().sum() - sales.shipped.sum().sum() == sale["Quantity"]


def test_only_copies_from_the_sheet_overlap_are_dropped():
    raw = raw_lines(10)
    repeated = pd.concat([raw.iloc[:50], raw.iloc[[49]], raw.iloc[50:]])  # same line, same invoice
    overlap = raw[raw["time"] >= raw["time"].max() - pd.Timedelta(days=9)]
    later = raw.assign(time=raw["time"] + pd.Timedelta(days=70), Invoice="7" + raw["Invoice"])
    both = pd.concat([repeated, overlap, later], ignore_index=True)
    _, counts = mark_lines(both)
    assert counts["copied or repeated lines"] == len(overlap)
    _, old = mark_lines(both, keep_repeats=False)
    assert old["copied or repeated lines"] == len(overlap) + 1


@pytest.mark.parametrize("week", [60, 80])
def test_nothing_after_the_origin_changes_what_was_known(week: int):
    raw = raw_lines()
    origin = START + week * WEEK
    changed = raw.copy()
    future = changed["time"] >= origin
    changed.loc[future, "Quantity"] = 5000
    changed.loc[future, "Price"] = 99.0
    changed.loc[future, "Description"] = "GARDEN SIGN"
    changed.loc[future, "customer"] = 1.0
    tables = []
    for data in (raw, changed):
        sales = as_sales(data)
        units, price = sales.history(origin)
        table = history_features(units, price, sales.groups(origin))
        table = table.join(line_features(sales.known(origin), origin))
        tables.append(table.assign(eligible=table.index.isin(sales.eligible(origin))))
    pd.testing.assert_frame_equal(*tables)
    assert set(columns()) <= set(tables[0]) | set(calendar_features(origin))


def test_training_uses_complete_and_known_outcomes_only(monkeypatch, tmp_path):
    sales = as_sales(raw_lines())
    origin = sales.test_start
    table = pd.concat(
        [
            history_features(*sales.history(week), sales.groups(week))
            .join(line_features(sales.known(week), week))
            .assign(**calendar_features(week), origin=week, eligible=True)
            .rename_axis("sku")
            .reset_index()
            for week in sales.weeks[60:]
        ]
    )
    monkeypatch.setattr(study, "load", lambda kind, path: sales)
    monkeypatch.setattr(study, "feature_table", lambda *_: table)
    train, test = study.split("uci", "", tmp_path, origin)
    assert train["origin"].max() == origin - 4 * WEEK
    assert (test["origin"] == origin).all()
    last = train[train["origin"] == train["origin"].max()].set_index("sku")
    known = sales.matrix(sales.known(origin))
    expected = known.loc[:, (known.columns >= origin - 4 * WEEK) & (known.columns < origin)]
    np.testing.assert_allclose(last["y"], expected.sum(axis=1).reindex(last.index))
    np.testing.assert_allclose(train["y_regular"] + train["y_bulk"], train["y"])


def skewed_history(products: int = 400, weeks: int = 70) -> pd.DataFrame:
    rng = np.random.default_rng(3)
    units = rng.poisson(np.exp(rng.normal(2, 1, products))[:, None], (products, weeks))
    units = units * np.where(rng.random(units.shape) < 0.06, 15, 1)  # rare bulk orders
    return pd.DataFrame(
        units.astype(float), columns=pd.date_range(START, periods=weeks, freq="7D")
    ).rename(index=str)


def test_median_has_lower_absolute_error_and_the_mean_has_lower_bias():
    units = skewed_history()
    rows = []
    for week in range(20, 67):
        table = history_features(units.iloc[:, :week])
        rows.append(table.assign(y=units.iloc[:, week : week + 4].sum(axis=1), week=week))
    data = pd.concat(rows, ignore_index=True)
    train, test = data[data["week"] <= 52], data[data["week"] >= 56]
    model = DirectForecaster(["mean_4", "mean_13", "mean_26", "median_13", "interval"])
    out = model.fit(train, train["y"]).predict(test)
    assert (out >= 0).all().all()
    wape = (out.sub(test["y"], axis=0)).abs().sum() / test["y"].sum()
    bias = out.sum() / test["y"].sum() - 1
    assert wape["median"] < wape["mean"]
    assert bias["median"] < -0.1
    assert abs(bias["mean"]) < 0.05
    again = model.fit(train, train["y"]).predict(test)
    pd.testing.assert_frame_equal(out, again)


def test_demand_patterns_and_product_groups():
    table = pd.DataFrame({"interval": [1.0, 1.0, 3.0, 3.0], "size_cv2": [0.1, 0.9, 0.1, 0.9]})
    assert demand_pattern(table).tolist() == ["smooth", "erratic", "intermittent", "lumpy"]
    names = pd.Series(["RED TEA MUG", "XMAS TREE BAG", "MYSTERY ITEM", None])
    assert category_of(names).tolist() == ["kitchen", "christmas", "other", "other"]


def test_smoothing_family():
    steady = np.full((1, 60), 5.0)
    for method in (smoothing, croston):
        assert method(steady, 0.2)[0] == pytest.approx(20)
    assert sba(steady, 0.2)[0] == pytest.approx(18)
    assert tsb(steady, 0.2, 0.1)[0] == pytest.approx(20)
    dying = np.concatenate([steady[:, :40], np.zeros((1, 20))], axis=1)
    # Croston only learns when something sells, TSB also learns from silence.
    assert croston(dying, 0.2)[0] > 10 > tsb(dying, 0.2, 0.2)[0]


def test_scores_and_paired_comparison():
    rng = np.random.default_rng(0)
    rows = pd.DataFrame(
        {"sku": np.tile(np.arange(300), 3), "origin": np.repeat([1, 2, 3], 300),
         "actual": rng.poisson(40, 900).astype(float)}
    )  # fmt: skip
    rows["good"] = rows["actual"] + rng.normal(0, 5, 900)
    rows["poor"] = rows["actual"] + rng.normal(0, 10, 900)
    result = compare(rows, "good", "poor", draws=300)
    expected = score(rows, "good")["wape"] - score(rows, "poor")["wape"]
    assert result["difference"] == pytest.approx(expected)
    assert result["low_products"] < result["difference"] < result["high_products"] < 0
    assert result["periods_better"] == 3
    same = compare(rows, "good", "good", draws=50)
    assert same["difference"] == same["low_products"] == 0
    flat = pd.DataFrame([[4.0] * 52, [0.0, 0, 0, 0, 8, 0, 0, 0] * 6 + [0.0] * 4])
    assert naive_scale(flat).tolist() == pytest.approx([1.0, 8.0 * 12 / 12])


def test_reconciled_products_add_up_to_the_higher_forecast():
    units = skewed_history(30)
    product = units.iloc[:, -4:].sum(axis=1)
    group = pd.Series(np.where(np.arange(30) < 10, "a", "b"), index=units.index)
    out = reconcile(product, group, units)
    assert out["bottom-up"].equals(product)
    low, high = sorted([out["bottom-up"].sum(), out["top-down"].sum()])
    assert low <= out["average"].sum() <= high
    assert out["average"].sum() ** 2 == pytest.approx(low * high)
    rows = out.assign(actual=product, group=group, origin=1).rename_axis("sku").reset_index()
    scores = level_scores(rows, ["bottom-up", "top-down"]).set_index(["level", "method"])
    assert scores.loc[("product", "bottom-up"), "wape"] == 0
    top_down = scores.xs("top-down", level="method")["wape"]
    assert top_down["business"] <= top_down["product"] + 1e-9


def test_stock_costs():
    rows = pd.DataFrame({"actual": [10.0, 10.0], "price": [2.0, 2.0]})
    perfect = stock_outcome(rows, rows["actual"], Costs())
    assert perfect["total_cost"] == 0
    assert perfect["service_level"] == 1
    short = stock_outcome(rows, pd.Series([5.0, 10.0]), Costs(margin=0.5))
    assert short["lost_margin"] == pytest.approx(5 * 2 * 0.5)
    assert short["service_level"] == pytest.approx(0.75)
    rng = np.random.default_rng(1)
    past = pd.DataFrame({"actual": rng.gamma(2, 20, 4000), "price": 1.0, "flat": 40.0})
    table = inventory(past, past, ["flat"]).query("scenario == 'base'").set_index("policy")
    assert (
        table.loc["with safety stock", "total_cost"] < table.loc["stock = forecast", "total_cost"]
    )


def test_error_attribution_covers_all_error():
    rng = np.random.default_rng(0)
    n = 200
    names = {*DIMENSIONS.values(), "mean_26", "std_26"} - {"cv"}
    rows = pd.DataFrame({name: rng.random(n) + 0.1 for name in names})
    rows = rows.assign(sku=np.arange(n), group="a", origin=START, y=rng.poisson(9, n) + 1.0)
    rows["f"] = 5.0
    table = attribution(rows, "f")
    shares = table.groupby("dimension")["share_of_error"].sum()
    np.testing.assert_allclose(shares, 1.0)
    top = concentration(rows, "f")
    assert top["products"].is_monotonic_increasing


def test_m5_files_become_complete_weeks(tmp_path):
    days = pd.date_range("2011-01-29", periods=7 * 20 + 3, freq="D")  # starts on a Saturday
    names = [f"d_{i + 1}" for i in range(len(days))]
    calendar = pd.DataFrame({"date": days, "d": names})
    calendar["wm_yr_wk"] = 11101 + np.arange(len(days)) // 7
    calendar.to_csv(tmp_path / "calendar.csv", index=False)
    stores = pd.DataFrame(
        {"id": ["x1", "x2"], "item_id": "FOODS_1_001", "dept_id": "FOODS_1", "cat_id": "FOODS",
         "store_id": ["CA_1", "TX_1"], "state_id": ["CA", "TX"]}
    )  # fmt: skip
    sold = pd.DataFrame(np.tile(np.arange(len(days)), (2, 1)), columns=names)
    stores.join(sold).to_csv(tmp_path / "sales_train_evaluation.csv", index=False)
    weeks = calendar["wm_yr_wk"].unique()
    prices = pd.DataFrame(
        {"store_id": np.repeat(["CA_1", "TX_1"], len(weeks)), "item_id": "FOODS_1_001",
         "wm_yr_wk": np.tile(weeks, 2), "sell_price": np.repeat([1.0, 3.0], len(weeks))}
    )  # fmt: skip
    prices.to_csv(tmp_path / "sell_prices.csv", index=False)
    data = Stores.load(tmp_path)
    assert data.weeks[0] == pd.Timestamp("2011-01-31")
    assert (data.weeks.day_of_week == 0).all()
    assert data.units.iloc[0, 0] == 2 * sum(range(2, 9))  # Monday to Sunday, both stores
    assert (data.price.iloc[0] == 2.0).all()
    assert len(Stores.load(tmp_path, by_state=True).units) == 2
    assert data.weeks[-1] + WEEK <= days[-1] + pd.Timedelta(days=1)
