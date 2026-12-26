"""Forecast test on real sales: UCI Online Retail II. The rules are fixed in PROTOCOL.md, part A.

python -m evaluation.real_data path/to/online_retail_II.xlsx
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from pricepilot.forecasting.health import interval_coverage
from pricepilot.forecasting.training import forecast_metrics, train_and_select

TEST_WEEKS = 12
OUTPUT = Path("docs/results/real_data")


def read_lines(path: Path) -> pd.DataFrame:
    """Order lines of both yearly sheets."""
    if path.suffix == ".parquet":
        lines = pd.read_parquet(path)
    else:
        lines = pd.concat(pd.read_excel(path, sheet_name=None), ignore_index=True)
    lines = lines.rename(columns={"Customer ID": "customer", "InvoiceDate": "time"})
    text = {c: lines[c].astype(str).str.strip().str.upper() for c in ("Invoice", "StockCode")}
    return lines.assign(**text, time=pd.to_datetime(lines["time"]))


def clean_lines(lines: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """Apply cleaning rules 1 to 4 and count what each removes."""
    kept, counts = lines, {"raw lines": len(lines)}

    def keep(mask: pd.Series, reason: str) -> None:
        nonlocal kept
        counts[reason] = int((~mask).sum())
        kept = kept[mask]

    keep(~kept.duplicated(), "exact duplicates")
    keep(kept["StockCode"].str.fullmatch(r"\d{5}[A-Z]*"), "not a product")
    keep(kept["Price"] > 0, "no positive price")
    cancelled = kept["Invoice"].str.startswith("C")
    cancellations = kept[cancelled & kept["customer"].notna()]
    keep(~cancelled & (kept["Quantity"] > 0), "cancellation and correction lines")

    # Pair every cancellation with the latest matching sale of the previous 30 days.
    sales = kept[kept["customer"].notna()].reset_index(names="row").sort_values("time")
    pairs = pd.merge_asof(
        cancellations.assign(Quantity=-cancellations["Quantity"]).sort_values("time")[
            ["customer", "StockCode", "Quantity", "time"]
        ],
        sales[["customer", "StockCode", "Quantity", "time", "row"]].assign(sold=sales["time"]),
        on="time",
        by=["customer", "StockCode", "Quantity"],
        tolerance=pd.Timedelta(days=30),
    )
    keep(~kept.index.isin(pairs["row"].dropna()), "sales cancelled in full within 30 days")
    counts["lines used"] = len(kept)
    return kept, counts


def weekly_panel(lines: pd.DataFrame) -> pd.DataFrame:
    """Product-week panel in the layout of the product's own forecasting code (rules 5 to 7)."""
    week = lines["time"].dt.normalize() - pd.to_timedelta(lines["time"].dt.weekday, unit="D")
    first, last = lines["time"].min().normalize(), lines["time"].max().normalize()
    start = first if first.weekday() == 0 else first + pd.Timedelta(days=7 - first.weekday())
    end = last - pd.Timedelta(days=last.weekday() + (0 if last.weekday() == 6 else 7))
    lines = lines.assign(week_start=week)[lambda d: d["week_start"].between(start, end)]
    grouped = lines.groupby(["StockCode", "week_start"])
    units, price = grouped["Quantity"].sum().unstack(), grouped["Price"].median().unstack()
    weeks = pd.date_range(start, end, freq="7D")
    units, price = units.reindex(columns=weeks), price.reindex(columns=weeks).ffill(axis=1)

    before = units[weeks[:-TEST_WEEKS]]
    eligible = (
        before[weeks[: -TEST_WEEKS - 52 + 1]].notna().any(axis=1)
        & (before.notna().sum(axis=1) >= 26)
        & before[weeks[-TEST_WEEKS - 13 : -TEST_WEEKS]].notna().any(axis=1)
    )
    units, price = units[eligible], price[eligible]
    panel = pd.DataFrame(
        {
            "units": units.fillna(0).stack(),
            "list_price": price.stack().reindex(units.fillna(0).stack().index),
        }
    ).dropna()  # weeks before a product's first sale have no price
    panel = panel.rename_axis(["sku", "week_start"]).reset_index()
    panel["product_id"] = pd.factorize(panel["sku"], sort=True)[0] + 1
    panel["log_list_price"] = panel["log_price"] = np.log(panel["list_price"])
    panel["launch_date"] = panel.groupby("product_id")["week_start"].transform("min")
    # Everything the dataset does not contain is left out or constant, never estimated.
    return panel.assign(
        region_id=1,
        category_id=1,
        brand_tier="Standard",
        promo_discount_pct=0.0,
        promo=0.0,
        is_stockout=False,
        on_hand_start=np.nan,
        competitor_price=np.nan,
    )


def score(results) -> dict[str, object]:
    """Test results of every model and results of the chosen model by sales volume."""
    scored = results.test_predictions
    totals = scored.assign(block=(scored["week_start"] - scored["week_start"].min()).dt.days // 28)
    totals = totals.groupby(["product_id", "block"])[["units", "prediction"]].sum()
    tier = pd.cut(totals["prediction"], [-1, 40, 200, np.inf], labels=["<40", "40-200", ">200"])
    return {
        "chosen": results.model_name,
        "models": results.comparison.to_dict("records"),
        "four_week": forecast_metrics(totals["units"], totals["prediction"]),
        "ranges": interval_coverage(
            scored.rename(columns={"units": "actual_units", "prediction": "forecast_units"})
        )["coverage"],
        "by_volume": {
            str(k): {"blocks": len(g), **forecast_metrics(g["units"], g["prediction"])}
            for k, g in totals.groupby(tier, observed=True)
        },
    }


def main() -> None:
    """Clean, forecast, score and save."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", type=Path)
    parser.add_argument("--label", default="current")
    args = parser.parse_args()
    lines, counts = clean_lines(read_lines(args.path))
    panel = weekly_panel(lines)
    counts |= {
        "products": panel["product_id"].nunique(),
        "weeks": panel["week_start"].nunique(),
        "zero_share": round(float((panel["units"] == 0).mean()), 3),
    }
    report = {"cleaning": counts, **score(train_and_select(panel))}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / f"{args.label}.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps(counts, indent=1))
    print(pd.DataFrame(report["models"]).round(3).to_string(index=False))
    print(report["chosen"], report["four_week"], report["by_volume"], sep="\n")


if __name__ == "__main__":
    main()
