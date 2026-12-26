"""Is the forecast still as good as it was when the model was chosen, and for which products?"""

from __future__ import annotations

from statistics import NormalDist

import numpy as np
import pandas as pd

from pricepilot.forecasting.features import HORIZON, as_forecast, build_features
from pricepilot.forecasting.models import Forecaster
from pricepilot.forecasting.training import (
    TEST_WEEKS,
    forecast_metrics,
    four_week_metrics,
    relative_error_by_volume,
)

WORSE_BY = 1.25  # recent error against the error measured when the model was chosen
MAX_BIAS = 0.10
TIERS = {"low": "Up to 10 units", "mid": "10 to 40 units", "high": "Over 40 units"}


def recent_accuracy(model: Forecaster, panel: pd.DataFrame, expected: float) -> dict[str, object]:
    """Score the last four full weeks as they would have been forecast four weeks earlier.

    The features of a week use only what was known four weeks before it. The check is useful when
    new weeks have arrived since the model was fitted; straight after training it is optimistic.

    Args:
        expected: Test error (4-week WAPE) recorded when the model was chosen.
    """
    frame = build_features(panel)
    known = frame[frame["trainable"]]
    recent = known[known["week_start"] > known["week_start"].max() - pd.Timedelta(weeks=HORIZON)]
    metrics = four_week_metrics(recent.assign(prediction=model.predict(as_forecast(recent))))
    reasons = []
    if metrics["wape"] > WORSE_BY * expected:
        reasons.append(f"error {metrics['wape']:.0%} against {expected:.0%} when chosen")
    if abs(metrics["bias"]) > MAX_BIAS:
        reasons.append(f"forecasts are {metrics['bias']:+.0%} off in total")
    return {
        "weeks": HORIZON,
        "wape_4w": metrics["wape"],
        "expected_wape_4w": expected,
        "bias": metrics["bias"],
        "retrain": bool(reasons),
        "reasons": reasons,
    }


def _four_week_totals(holdout: pd.DataFrame) -> pd.DataFrame:
    """Product totals per four-week block. Expects the ``forecast_holdout`` dataset."""
    week = pd.to_datetime(holdout["week_start"])
    block = (week - week.min()).dt.days // 28
    totals = holdout.groupby([holdout["product_id"], block.rename("block")])[
        ["actual_units", "forecast_units"]
    ].sum()
    return totals.reset_index()


def accuracy_by(holdout: pd.DataFrame, products: pd.DataFrame, by: str) -> pd.DataFrame:
    """Four-week error and bias on unseen weeks by ``category_name`` or by ``volume``."""
    totals = _four_week_totals(holdout).merge(
        products[["product_id", "category_name"]], on="product_id"
    )
    totals["volume"] = pd.cut(
        totals["forecast_units"], [-np.inf, 10, 40, np.inf], labels=list(TIERS.values())
    ).astype(str)
    rows = []
    for name, group in totals.groupby(by):
        metrics = forecast_metrics(group["actual_units"], group["forecast_units"])
        rows.append(
            {by: name, "products": group["product_id"].nunique(),
             "units": int(group["actual_units"].sum()),
             "wape_4w": metrics["wape"], "bias": metrics["bias"]}
        )  # fmt: skip
    result = pd.DataFrame(rows)
    if by == "volume":
        order = {name: i for i, name in enumerate(TIERS.values())}
        return result.sort_values(by, key=lambda names: names.map(order), ignore_index=True)
    return result.sort_values("wape_4w", ignore_index=True)


def interval_coverage(holdout: pd.DataFrame, levels: tuple[float, ...] = (0.5, 0.8, 0.9)) -> dict:
    """Share of four-week totals inside the demand ranges the pricing engine assumes.

    The spread is measured on one half of the products and checked on the other half, both ways,
    so no product helps to set the range it is judged by.
    """
    renamed = holdout.rename(columns={"actual_units": "units", "forecast_units": "prediction"})
    renamed["week_start"] = pd.to_datetime(renamed["week_start"])
    totals = _four_week_totals(holdout)
    even = totals["product_id"] % 2 == 0
    z = np.empty(len(totals))
    for half in (True, False):
        spread = relative_error_by_volume(renamed[(renamed["product_id"] % 2 == 0) != half])
        chosen = (even == half).to_numpy()
        tier = pd.cut(totals["forecast_units"], [-np.inf, 10, 40, np.inf], labels=list(TIERS))
        error = np.log((totals["actual_units"] + 0.5) / (totals["forecast_units"] + 0.5))
        z[chosen] = (error / tier.astype(str).map(spread))[chosen]
    return {
        "blocks": TEST_WEEKS // HORIZON,
        "coverage": {
            f"{level:.0%}": float((np.abs(z) <= NormalDist().inv_cdf((1 + level) / 2)).mean())
            for level in levels
        },
    }
