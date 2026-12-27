"""Run the study. Tables go to docs/results/forecast_v2, working files to a cache folder.

python -m evaluation.forecast_v2.study validate path/to/online_retail_II.xlsx
python -m evaluation.forecast_v2.study experiments path/to/online_retail_II.xlsx [--stage models]
python -m evaluation.forecast_v2.study test path/to/online_retail_II.xlsx
python -m evaluation.forecast_v2.study external path/to/m5_folder
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from evaluation.forecast_v2.experiments import STAGES, baselines
from evaluation.forecast_v2.features import WEEKLY_GROUPS, columns, line_features
from evaluation.forecast_v2.hierarchy import reconcile
from evaluation.forecast_v2.legacy import legacy_forecasts
from evaluation.forecast_v2.m5 import Stores
from evaluation.forecast_v2.scoring import naive_scale, score
from evaluation.forecast_v2.uci import HORIZON, WEEK, Sales
from pricepilot.forecasting.direct import (
    MIN_AGE,
    DirectForecaster,
    calendar_features,
    history_features,
)

OUTPUT = Path("docs/results/forecast_v2")
FOLDS = 8
STEP = 2  # a training origin every second week
LONGEST = 104  # and none older than this many weeks
LEGACY_WEEKS = 156  # history given to the original models
WORKERS, THREADS = 8, 2
NOT_FORECASTS = ("sku", "origin", "actual", "scale", "group", "price")


@cache
def load(kind: str, path: str) -> Sales | Stores:
    if kind == "uci":
        return Sales.load(Path(path))
    return Stores.load(Path(path), by_state=kind == "m5 states")


def _features(job: tuple[str, str, pd.Timestamp]) -> pd.DataFrame:
    kind, path, origin = job
    data = load(kind, path)
    units, price = data.history(origin)
    table = history_features(units, price, data.groups(origin))
    if isinstance(data, Sales):
        table = table.join(line_features(data.known(origin), origin))
    table = table.assign(**calendar_features(origin), origin=origin)
    table["eligible"] = table.index.isin(data.eligible(origin))
    return table.rename_axis("sku").reset_index()


def feature_table(
    kind: str,
    path: str,
    cache_folder: Path,
    since: pd.Timestamp | None = None,
    until: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Features of every product at every weekly origin, each from the past of that origin."""
    file = cache_folder / f"features_{kind.replace(' ', '_')}.parquet"
    if not file.exists():
        weeks = load(kind, path).weeks[MIN_AGE:]
        weeks = weeks[-(LONGEST + 12 + HORIZON * (FOLDS + 1)) :]
        with ProcessPoolExecutor(3 if kind == "m5 states" else WORKERS) as pool:
            parts = list(pool.map(_features, [(kind, path, w) for w in weeks], chunksize=4))
        cache_folder.mkdir(parents=True, exist_ok=True)
        pd.concat(parts, ignore_index=True).to_parquet(file)
    span = [("origin", ">=", since), ("origin", "<=", until)] if until is not None else None
    return pd.read_parquet(file, filters=span)


def _bulk_parts(sales: Sales, now: pd.Timestamp, origins: list[pd.Timestamp]) -> pd.DataFrame:
    """Outcome split into regular and unusually large orders. Limits come from the year before."""
    known = sales.known(now)
    orders = known.groupby(["StockCode", "Invoice"])["Quantity"].sum().to_frame("units")
    orders["time"] = known.groupby(["StockCode", "Invoice"])["time"].first()
    orders = orders.reset_index(level=0)
    parts = []
    for origin in origins:
        past = orders[(orders["time"] < origin) & (orders["time"] >= origin - 52 * WEEK)]
        size = past.groupby("StockCode")["units"]
        limit = np.maximum(size.quantile(0.99), 5 * size.median())
        ahead = (orders["time"] >= origin) & (orders["time"] < origin + HORIZON * WEEK)
        rows = orders[ahead & orders["StockCode"].isin(limit.index)]
        large = rows["units"] > rows["StockCode"].map(limit)
        table = pd.DataFrame(
            {
                "y_regular": rows[~large].groupby("StockCode")["units"].sum(),
                "y_bulk": rows[large].groupby("StockCode")["units"].sum(),
            }
        )
        parts.append(table.rename_axis("sku").reset_index().assign(origin=origin))
    return pd.concat(parts, ignore_index=True)


def split(
    kind: str, path: str, cache_folder: Path, origin: pd.Timestamp, products: pd.Index | None = None
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Training rows whose outcome was complete and known at ``origin``, and the rows to score."""
    data = load(kind, path)
    table = feature_table(kind, path, cache_folder, origin - LONGEST * WEEK, origin)
    ago = (origin - table["origin"]).dt.days // 7
    train = table[(ago >= HORIZON) & (ago <= LONGEST) & (ago % STEP == 0)].copy()
    units = data.history(origin)[0]
    row, column = units.index.get_indexer(train["sku"]), units.columns.get_indexer(train["origin"])
    values = units.to_numpy()
    for week in range(HORIZON):
        train[f"y_week{week + 1}"] = values[row, column + week]
    train["y"] = train[[f"y_week{i + 1}" for i in range(HORIZON)]].sum(axis=1)
    if isinstance(data, Sales):
        parts = _bulk_parts(data, origin, list(train["origin"].unique()))
        train = train.merge(parts, on=["sku", "origin"], how="left")
        train[["y_regular", "y_bulk"]] = train[["y_regular", "y_bulk"]].fillna(0.0)
    train = train[(train["age"] >= MIN_AGE) & (train["mean_26"] > 0)].reset_index(drop=True)
    test = table[table["origin"] == origin].set_index("sku")
    chosen = test.index[test["eligible"]] if products is None else products
    return train, test.loc[chosen]


def forecasts(job: tuple[str, str, Path, pd.Timestamp, pd.Index | None]) -> pd.DataFrame:
    """Outcome and forecasts of the simple, original and new methods for one period."""
    kind, path, cache_folder, origin, products = job
    with threadpool_limits(THREADS):
        train, test = split(kind, path, cache_folder, origin, products)
        data = load(kind, path)
        units, price = data.history(origin)
        units, price = units.loc[test.index], price.loc[test.index]
        groups = None if kind == "uci" else WEEKLY_GROUPS
        new = DirectForecaster(columns(groups)).fit(train, train["y"]).predict(test)
        out = baselines(units).join(new.add_prefix("new "))
        old = legacy_forecasts(units.iloc[:, -LEGACY_WEEKS:], price.iloc[:, -LEGACY_WEEKS:])
        out = out.join(old.add_prefix("original "))
        out["actual"] = data.outcome(origin, test.index)
        out["scale"] = naive_scale(units)
        out["group"], out["price"] = data.groups(origin).reindex(test.index), price.iloc[:, -1]
        balanced = reconcile(out["new median"], out["group"], units)["average"]
        out.insert(out.columns.get_loc("new mean") + 1, "new balanced", balanced)
    return out.rename_axis("sku").reset_index().assign(origin=origin)


def run_periods(kind: str, path: str, cache_folder: Path, test: bool) -> pd.DataFrame:
    """Forecasts of all validation periods, or of all test periods for the fixed test products."""
    data = load(kind, path)
    origins = data.test_origins if test else data.validation_origins(FOLDS)
    products = data.eligible(data.test_start) if test else None
    feature_table(kind, path, cache_folder)
    jobs = [(kind, path, cache_folder, origin, products) for origin in origins]
    # The item-by-state tables are three times as large: fewer at once, or memory runs out.
    workers = 2 if kind == "m5 states" else min(WORKERS, len(jobs))
    with ProcessPoolExecutor(workers) as pool:
        return pd.concat(pool.map(forecasts, jobs), ignore_index=True)


def _experiment(job: tuple[str, Path, pd.Timestamp, str, str]) -> dict:
    path, cache_folder, origin, stage, name = job
    with threadpool_limits(THREADS):
        train, test = split("uci", path, cache_folder, origin)
        predicted = np.asarray(STAGES[stage][name](train, test), dtype=float)
        rows = pd.DataFrame({"actual": load("uci", path).outcome(origin, test.index)})
        result = score(rows.assign(forecast=predicted), "forecast")
    return {"stage": stage, "name": name, "origin": origin, **result}


def run_experiments(path: str, cache_folder: Path, stages: list[str]) -> pd.DataFrame:
    """Score every alternative on validation periods. The test period is never touched."""
    feature_table("uci", path, cache_folder)
    periods = load("uci", path).validation_origins(FOLDS)
    jobs = [
        (path, cache_folder, origin, stage, name)
        for stage in stages
        for name in STAGES[stage]
        for origin in (periods[:4] if stage == "settings" else periods)
    ]
    with ProcessPoolExecutor(WORKERS) as pool:
        return pd.DataFrame(pool.map(_experiment, jobs))


def summary(rows: pd.DataFrame) -> pd.DataFrame:
    """Mean of the period scores and the pooled score of every forecast column."""
    names = [c for c in rows if c not in NOT_FORECASTS]
    out = {}
    for name in names:
        periods = [score(part, name) for _, part in rows.groupby("origin")]
        pooled = score(rows, name)
        out[name] = {"mean_wape": np.mean([p["wape"] for p in periods]), **pooled}
        out[name]["worst_wape"] = max(p["wape"] for p in periods)
    return pd.DataFrame(out).T.rename_axis("forecast").reset_index()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["validate", "experiments", "test", "external"])
    parser.add_argument("path")
    parser.add_argument("--cache", type=Path, default=Path("data/forecast_v2"))
    parser.add_argument("--level", choices=["m5_items", "m5_item_states"], action="append")
    parser.add_argument("--stage", choices=list(STAGES), action="append")
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)

    def save(rows: pd.DataFrame, name: str) -> None:
        rows.to_parquet(args.cache / f"{name}.parquet")
        table = summary(rows)
        table.to_csv(OUTPUT / f"{name}.csv", index=False, float_format="%.6g", lineterminator="\n")
        print(name, table.sort_values("wape").round(4).to_string(index=False), sep="\n")

    steps: dict[str, Callable[[], None]] = {
        "validate": lambda: save(run_periods("uci", args.path, args.cache, False), "validation"),
        "test": lambda: save(run_periods("uci", args.path, args.cache, True), "uci_test"),
    }
    if args.step in steps:
        steps[args.step]()
    elif args.step == "experiments":
        for stage in args.stage or list(STAGES):
            rows = run_experiments(args.path, args.cache, [stage])
            file = OUTPUT / f"experiments_{stage}.csv"
            rows.to_csv(file, index=False, float_format="%.6g", lineterminator="\n")
            print(rows.groupby("name")[["wape", "bias"]].mean().sort_values("wape").round(4))
    else:
        for kind, name in (("m5", "m5_items"), ("m5 states", "m5_item_states")):
            if args.level and name not in args.level:
                continue
            validation = run_periods(kind, args.path, args.cache, False)
            save(validation, f"{name}_validation")
            save(run_periods(kind, args.path, args.cache, True), f"{name}_test")
            print(json.dumps({"level": name, "products": int(validation["sku"].nunique())}))


if __name__ == "__main__":
    main()
