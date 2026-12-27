"""Tables behind the research report, from the forecasts that ``study`` saved.

python -m evaluation.forecast_v2.analysis path/to/online_retail_II.xlsx path/to/m5_folder
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd
from sklearn.inspection import permutation_importance
from threadpoolctl import threadpool_limits

from evaluation.forecast_v2 import study
from evaluation.forecast_v2.diagnosis import attribution, bulk_effect, concentration, order_luck
from evaluation.forecast_v2.features import FEATURE_GROUPS, columns
from evaluation.forecast_v2.hierarchy import level_scores, reconcile
from evaluation.forecast_v2.impact import inventory, pricing_stability
from evaluation.forecast_v2.scoring import compare, score
from pricepilot.forecasting.direct import (
    DirectForecaster,
    demand_level,
    demand_pattern,
    relative_inputs,
)
from pricepilot.forecasting.training import SIMPLICITY_TOLERANCE
from pricepilot.services.store import SnapshotStore, load_optimizer_inputs

NEW = ["new median", "new balanced", "new mean"]
PUBLISHED = "original Poisson and seasonal average"  # what the original evaluation selected
ORDER = [
    "Seasonal naive", "13-week moving average", "Seasonal moving average", "Poisson regression",
    "Poisson and seasonal average", "Random forest", "XGBoost",
]  # fmt: skip


def simple_methods(rows: pd.DataFrame) -> list[str]:
    skip = (*study.NOT_FORECASTS, *NEW)
    return [c for c in rows if c not in skip and not c.startswith("original")]


def best_simple(rows: pd.DataFrame) -> str:
    """The simple forecast with the lowest error on these very rows."""
    return min(simple_methods(rows), key=lambda name: score(rows, name)["wape"])


def original_choice(validation: pd.DataFrame) -> str:
    """What the original selection rule picks: the simplest within 1% of the best."""
    mean = {
        name: validation.groupby("origin")
        .apply(lambda part, name=name: score(part, f"original {name}")["wape"])
        .mean()
        for name in ORDER
    }
    limit = min(mean.values()) * (1 + SIMPLICITY_TOLERANCE)
    return "original " + next(name for name in ORDER if mean[name] <= limit)


def headline(validation: pd.DataFrame, test: pd.DataFrame) -> dict:
    """Scores and paired comparisons of the new forecasts on the test periods."""
    simple, old = best_simple(test), original_choice(validation)
    shown = {"strongest simple": simple, "original system": old, "13-week average": None}
    shown["13-week average"] = "13-week average"
    out = {
        "periods": sorted(test["origin"].dt.strftime("%Y-%m-%d").unique()),
        "products": int(test["sku"].nunique()),
        "forecasts": len(test),
        "scores": {name: score(test, name) for name in [*NEW, *dict.fromkeys(shown.values())]},
        "names": shown,
        "comparisons": {
            f"{new} vs {label}": compare(test, new, name)
            for new in NEW
            for label, name in shown.items()
            if label != "13-week average"
        },
    }
    return out


def by_segment(rows: pd.DataFrame, features: pd.DataFrame, methods: list[str]) -> pd.DataFrame:
    """Scores by demand pattern, volume quarter and period."""
    rows = rows.merge(features[["sku", "origin", "interval", "size_cv2", "mean_13"]])
    volume = pd.qcut(rows["mean_13"].rank(method="first"), 4, labels=False) + 1
    cuts = {
        "demand pattern": demand_pattern(rows),
        "volume quarter": volume.map(lambda q: f"{q} of 4"),
        "period": rows["origin"].dt.strftime("%Y-%m-%d"),
    }
    out = []
    for dimension, cut in cuts.items():
        for segment, part in rows.groupby(cut):
            for method in methods:
                result = score(part, method)
                out.append(
                    {"dimension": dimension, "segment": segment, "forecasts": len(part),
                     "share_of_units": part["actual"].sum() / rows["actual"].sum(),
                     "method": method, "wape": result["wape"], "bias": result["bias"]}
                )  # fmt: skip
    return pd.DataFrame(out)


def importance(path: str, cache: Path) -> pd.DataFrame:
    """Rise in weighted absolute error when one input is shuffled, on the last validation period."""
    origin = study.load("uci", path).validation_origins(1)[0]
    train, test = study.split("uci", path, cache, origin)
    model = DirectForecaster(columns()).fit(train, train["y"])
    x, level = relative_inputs(test, model.columns), demand_level(test)
    actual = study.load("uci", path).outcome(origin, test.index)
    found = permutation_importance(
        model._median, x, actual / level, scoring="neg_mean_absolute_error",
        sample_weight=level, n_repeats=10, random_state=0,
    )  # fmt: skip
    group = {name: g for g, names in FEATURE_GROUPS.items() for name in names}
    base = ((model.predict(test)["median"] - actual).abs()).sum() / level.sum()
    table = pd.DataFrame(
        {"feature": x.columns, "group": [group.get(c, "level") for c in x.columns],
         "error_increase": found.importances_mean / base, "std": found.importances_std / base}
    )  # fmt: skip
    return table.sort_values("error_increase", ascending=False)


def levels(rows: pd.DataFrame, history, old: str) -> pd.DataFrame:
    """Product, category and business accuracy, with and without reconciliation."""
    parts = []
    for origin, part in rows.groupby("origin"):
        part = part.set_index("sku")
        units = history(origin)
        table = part[["actual", "origin", "group", "13-week average", old, "new median"]]
        for name in ("median", "mean"):
            made = reconcile(part[f"new {name}"], part["group"], units)
            table = table.join(made.add_prefix(f"{name}, "))
        parts.append(table.drop(columns="new median").reset_index())
    rows = pd.concat(parts, ignore_index=True)
    fixed = ("sku", "origin", "group", "actual")
    return level_scores(rows, [c for c in rows if c not in fixed])


def original_and_corrected(validation: pd.DataFrame, test: pd.DataFrame) -> pd.DataFrame:
    """The published results next to a rerun without hindsight. Same models, same products."""
    published = json.loads(Path("docs/results/real_data/v4.json").read_text(encoding="utf-8"))
    rows = pd.DataFrame(published["models"]).set_index("model")
    last = sorted(validation["origin"].unique())[-4:]  # the original used four periods
    out = []
    for name in ORDER:
        periods = [score(validation[validation["origin"] == o], f"original {name}") for o in last]
        again = score(test, f"original {name}")
        out.append(
            {"model": name,
             "published_validation": rows.loc[name, "cv_wape_4w"],
             "corrected_validation": sum(p["wape"] for p in periods) / len(periods),
             "published_test": rows.loc[name, "test_wape_4w"], "corrected_test": again["wape"],
             "published_bias": rows.loc[name, "test_bias"], "corrected_bias": again["bias"]}
        )  # fmt: skip
    return pd.DataFrame(out)


def _stale_period(job: tuple[str, Path, pd.Timestamp]) -> dict:
    path, cache, origin = job
    actual_of = study.load("uci", path).outcome
    table = study.feature_table("uci", path, cache, origin - 120 * study.WEEK, origin)
    own = [c for c in columns() if c not in FEATURE_GROUPS["calendar"]]
    names = list(dict.fromkeys(["mean_4", "mean_13", "mean_26", "age", *own]))
    late = table[["sku", "origin", *names]].assign(origin=table["origin"] + 3 * study.WEEK)
    row: dict = {"origin": origin}
    with threadpool_limits(study.THREADS):
        train, test = study.split("uci", path, cache, origin)
        actual = actual_of(origin, test.index)
        old = [
            rows.drop(columns=names).merge(late, on=["sku", "origin"])
            for rows in (train, test.reset_index())
        ]
        for label, a, b in (("fresh", train, test), ("old", old[0], old[1].set_index("sku"))):
            made = DirectForecaster(columns()).fit(a, a["y"]).predict(b)
            made = made.reindex(test.index).fillna(0.0)
            for name in made:
                error = (made[name] - actual).abs().sum() / actual.sum()
                row[f"{name}, {label} data"] = float(error)
    return row


def stale_data(path: str, cache: Path) -> pd.DataFrame:
    """The new model with sales that end three weeks earlier, as in the original features."""
    origins = study.load("uci", path).validation_origins(study.FOLDS)
    with ProcessPoolExecutor(4) as pool:
        return pd.DataFrame(pool.map(_stale_period, [(path, cache, o) for o in origins]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("uci")
    parser.add_argument("m5")
    parser.add_argument("--cache", type=Path, default=Path("data/forecast_v2"))
    args = parser.parse_args()
    folder = study.OUTPUT

    def read(name: str) -> pd.DataFrame:
        return pd.read_parquet(args.cache / f"{name}.parquet")

    def save(table: pd.DataFrame, name: str) -> None:
        table.to_csv(folder / f"{name}.csv", index=False, float_format="%.6g", lineterminator="\n")

    uci = study.load("uci", args.uci)
    validation, test = read("validation"), read("uci_test")
    features = read("features_uci")
    scored = validation.drop(columns=["group"]).merge(features, on=["sku", "origin"])
    scored["group"] = validation["group"].to_numpy()
    results: dict = {"uci_test": headline(validation, test)}
    old = results["uci_test"]["names"]["original system"]

    save(original_and_corrected(validation, test), "original_and_corrected")
    save(stale_data(args.uci, args.cache), "stale_data")
    before = attribution(scored, PUBLISHED, "actual").assign(method=PUBLISHED)
    after = attribution(scored, "new median", "actual").assign(method="new median")
    save(pd.concat([before, after]), "error_attribution")
    save(
        pd.concat(
            concentration(rows, method, "actual").assign(sample=name, method=method)
            for name, rows in (("validation", validation), ("test", test))
            for method in (PUBLISHED, "new median")
        ),
        "error_concentration",
    )
    luck = order_luck(uci, uci.validation_origins(study.FOLDS) + uci.test_origins)
    luck["sample"] = (luck["origin"] >= uci.test_start).map({True: "test", False: "validation"})
    results["order_luck"] = (
        luck.groupby(["sample", "forecast"])["wape"].mean().unstack().to_dict("index")
    )
    large = [
        bulk_effect(uci, rows.assign(y=rows["actual"]), method).assign(sample=name, method=method)
        for name, rows in (("validation", validation), ("test", test))
        for method in (PUBLISHED, "new median")
    ]
    save(pd.concat(large), "largest_customer")
    save(importance(args.uci, args.cache), "feature_importance")
    methods = list(dict.fromkeys([*results["uci_test"]["names"].values(), *NEW]))
    save(by_segment(test, features, methods), "segments_uci_test")
    save(by_segment(validation, features, methods), "segments_uci_validation")
    save(levels(test, lambda o: uci.history(o)[0], old), "levels_uci_test")
    save(levels(validation, lambda o: uci.history(o)[0], old), "levels_uci_validation")
    stock = {"uci_test": inventory(validation, test, methods)}

    for name, kind in (("m5_items", "m5"), ("m5_item_states", "m5 states")):
        past, now = read(f"{name}_validation"), read(f"{name}_test")
        results[name] = headline(past, now)
        results[name]["validation comparisons"] = {
            new: compare(past, new, best_simple(past)) for new in NEW
        }
        data = study.load(kind, args.m5)
        table = read(f"features_{kind.replace(' ', '_')}")
        chosen = results[name]["names"]["original system"]
        shown = list(dict.fromkeys([*results[name]["names"].values(), *NEW]))
        save(by_segment(now, table, shown), f"segments_{name}")
        save(levels(now, lambda o, data=data: data.history(o)[0], chosen), f"levels_{name}")
        stock[name] = inventory(past, now, shown)
    save(pd.concat(t.assign(sample=n) for n, t in stock.items()), "simulated_inventory")
    inputs = load_optimizer_inputs(SnapshotStore(Path("assets/snapshot")))
    save(pricing_stability(inputs, validation, methods), "simulated_pricing_stability")
    text = json.dumps(results, indent=1, default=float) + "\n"
    (folder / "results.json").write_text(text, encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
