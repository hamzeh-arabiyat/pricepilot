"""The first-generation candidates, run without knowledge of the future."""

from __future__ import annotations

import numpy as np
import pandas as pd

from evaluation.forecast_v2.uci import WEEK
from pricepilot.forecasting.features import add_future_weeks, build_features
from pricepilot.forecasting.models import CANDIDATES


def legacy_panel(units: pd.DataFrame, price: pd.DataFrame) -> pd.DataFrame:
    """The original weekly panel from products by weeks, up to the forecast origin."""
    panel = pd.DataFrame(
        {
            "units": units.rename_axis(columns="week").stack(),
            "list_price": price.rename_axis(columns="week").stack(),
        }
    ).dropna()
    panel = panel.rename_axis(["sku", "week_start"]).reset_index()
    panel["product_id"] = pd.factorize(panel["sku"], sort=True)[0] + 1
    panel["log_list_price"] = panel["log_price"] = np.log(panel["list_price"])
    panel["launch_date"] = panel.groupby("product_id")["week_start"].transform("min")
    return panel.assign(
        region_id=1, category_id=1, brand_tier="Standard", promo_discount_pct=0.0, promo=0.0,
        is_stockout=False, on_hand_start=np.nan, competitor_price=np.nan,
    )  # fmt: skip


def legacy_forecasts(units: pd.DataFrame, price: pd.DataFrame) -> pd.DataFrame:
    """Four-week totals of every original candidate, fitted on all weeks given."""
    origin = units.columns[-1] + WEEK
    panel = legacy_panel(units, price)
    frame = build_features(add_future_weeks(panel))
    future = frame[frame["week_start"] >= origin]
    assert future["week_start"].max() == origin + 3 * WEEK
    train = frame[frame["trainable"] & (frame["week_start"] < origin)]
    out = {}
    for name, make in CANDIDATES.items():
        predicted = make().fit(train, train["units"].to_numpy(float)).predict(future)
        out[name] = pd.Series(predicted, index=future["sku"]).groupby(level=0).sum()
    return pd.DataFrame(out).reindex(units.index)
