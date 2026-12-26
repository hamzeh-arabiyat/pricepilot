"""Leakage-safe features for a four-week-ahead demand forecast.

Every feature is either known in advance (calendar, planned price, planned promotion, product
attributes) or observed at least ``HORIZON`` weeks before the target week. One model can
therefore forecast any of the next four weeks without peeking.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

HORIZON = 4

LAGGED_FEATURES = [
    "lag_4",
    "lag_5",
    "lag_6",
    "lag_8",
    "mean_4",
    "mean_8",
    "mean_13",
    "mean_26",
    "zero_share_13",
    "national_mean_4",
    "national_mean_13",
    "category_trend",
    "season_last_year",
    "competitor_gap",
    "weeks_of_supply",
    "stockout_share_4",
]
KNOWN_FEATURES = [
    "price_vs_recent",
    "promo_discount_pct",
    "log_list_price",
    "season_sin_1",
    "season_cos_1",
    "season_sin_2",
    "season_cos_2",
    "weeks_since_launch",
]
CATEGORICAL_FEATURES = ["category_id", "region_id", "brand_tier"]
FEATURES = LAGGED_FEATURES + KNOWN_FEATURES + CATEGORICAL_FEATURES


def add_future_weeks(panel: pd.DataFrame, weeks: int = HORIZON) -> pd.DataFrame:
    """Append rows for upcoming weeks, assuming today's list price and no promotion."""
    last_week = panel["week_start"].max()
    template = panel[panel["week_start"] == last_week].copy()
    template["units"] = np.nan
    template[["promo_discount_pct", "promo"]] = 0.0
    template["log_price"] = template["log_list_price"]
    template["is_stockout"] = False
    future = [
        template.assign(week_start=last_week + pd.Timedelta(weeks=k)) for k in range(1, weeks + 1)
    ]
    out = pd.concat([panel, *future], ignore_index=True)
    return out.sort_values(["product_id", "region_id", "week_start"], ignore_index=True)


def as_forecast(rows: pd.DataFrame) -> pd.DataFrame:
    """Rows as a live forecast would see them: the price of four weeks ago held, no promotion.

    Scoring with the prices that were really charged would leak, because management changes
    prices in response to demand that a forecast cannot know.
    """
    recent_price = rows["log_price"] - rows["price_vs_recent"]
    return rows.assign(
        log_list_price=rows["held_log_price"],
        price_vs_recent=rows["held_log_price"] - recent_price,
        promo_discount_pct=0.0,
    )


def _season_last_year(frame: pd.DataFrame, demand: pd.Series) -> pd.Series:
    """Category demand one year before the target week, relative to the 13 weeks a forecast for
    that week would have looked back on. NaN without enough history."""
    weekly = demand.groupby([frame["category_id"], frame["week_start"]]).mean().unstack(0)
    weekly = weekly.reindex(pd.date_range(weekly.index.min(), weekly.index.max(), freq="7D"))
    around = weekly.rolling(3, center=True, min_periods=2).mean()
    before = weekly.shift(HORIZON).rolling(13, min_periods=8).mean()
    ratio = (around / before.where(before > 0)).shift(52)
    wanted = pd.MultiIndex.from_arrays([frame["week_start"], frame["category_id"]])
    return pd.Series(ratio.stack().reindex(wanted).to_numpy(), index=frame.index)


def build_features(panel: pd.DataFrame) -> pd.DataFrame:
    """Add model features to a prepared panel (one row per product, region and week)."""
    frame = panel.sort_values(["product_id", "region_id", "week_start"], ignore_index=True)
    keys = [frame["product_id"], frame["region_id"]]
    # Stockout weeks say nothing about demand, so they are blanked before averaging.
    demand = frame["units"].where(~frame["is_stockout"].astype(bool)).astype(float)
    known = demand.groupby(keys).shift(HORIZON)

    def rolling(values: pd.Series, window: int) -> pd.Series:
        rolled = values.groupby(keys).rolling(window, min_periods=1).mean()
        return rolled.reset_index(level=[0, 1], drop=True).reindex(frame.index)

    for lag in (4, 5, 6, 8):
        frame[f"lag_{lag}"] = demand.groupby(keys).shift(lag)
    for window in (4, 8, 13, 26):
        frame[f"mean_{window}"] = rolling(known, window)
    frame["zero_share_13"] = rolling((known == 0).astype(float).where(known.notna()), 13)

    # Pooling regions separates a national demand shock from local noise.
    week_keys = [frame["product_id"], frame["week_start"]]
    frame["national_mean_4"] = frame["mean_4"].groupby(week_keys).transform("mean")
    frame["national_mean_13"] = frame["mean_13"].groupby(week_keys).transform("mean")
    market = frame.groupby(["category_id", "region_id", "week_start"])
    frame["category_trend"] = market["mean_4"].transform("mean") / market["mean_13"].transform(
        "mean"
    ).clip(lower=0.01)

    frame["season_last_year"] = _season_last_year(frame, demand)

    log_gap = frame["log_list_price"] - np.log(frame["competitor_price"])
    frame["competitor_gap"] = log_gap.groupby(keys).shift(HORIZON)
    stock = frame["on_hand_start"].groupby(keys).shift(HORIZON)
    frame["weeks_of_supply"] = (stock / frame["mean_13"].clip(lower=0.1)).clip(upper=60)
    out_of_stock = frame["is_stockout"].astype(float).groupby(keys).shift(HORIZON)
    frame["stockout_share_4"] = rolling(out_of_stock, 4)

    recent_price = rolling(frame["log_price"].groupby(keys).shift(HORIZON), 13)
    frame["price_vs_recent"] = frame["log_price"] - recent_price
    held = frame["log_list_price"].groupby(keys).shift(HORIZON)
    frame["held_log_price"] = held.fillna(frame["log_list_price"])
    week = frame["week_start"].dt.isocalendar().week.astype(float)
    for k in (1, 2):
        frame[f"season_sin_{k}"] = np.sin(2 * np.pi * k * week / 52.18)
        frame[f"season_cos_{k}"] = np.cos(2 * np.pi * k * week / 52.18)
    frame["weeks_since_launch"] = (
        (frame["week_start"] - pd.to_datetime(frame["launch_date"])).dt.days / 7
    ).clip(0, 52)

    same_week_last_year = demand.groupby(keys).shift(52)
    frame["seasonal_naive"] = same_week_last_year.fillna(frame["mean_13"])
    # The recent average, moved by what the category did at this time last year.
    season = frame["season_last_year"].fillna(1.0)
    frame["seasonal_average"] = frame["mean_13"] * season.clip(0.4, 2.5)
    frame["trainable"] = (
        frame["units"].notna() & ~frame["is_stockout"].astype(bool) & frame["mean_13"].notna()
    )
    return frame
