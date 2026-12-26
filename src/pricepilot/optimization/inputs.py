"""Assemble optimizer inputs from the product snapshot, forecast and elasticity estimates."""

from __future__ import annotations

import numpy as np
import pandas as pd

MIN_COMPETITORS = 2
STALE_DAYS = 21


def demand_error_for(base_units: pd.Series, relative_error: dict[str, float]) -> np.ndarray:
    """Look up out-of-sample forecast error by volume tier."""
    tiers = pd.cut(base_units, [-np.inf, 10, 40, np.inf], labels=["low", "mid", "high"])
    return tiers.astype(str).map(relative_error).to_numpy(dtype=float)


def usual_margin_price(unit_cost: pd.Series, usual_margin: pd.Series) -> pd.Series:
    """List price that earns a product's customary gross margin at the given cost."""
    return unit_cost / (1 - usual_margin)


def available_supply(
    on_hand: pd.Series, on_order: pd.Series, lead_time_weeks: pd.Series, horizon_weeks: int
) -> pd.Series:
    """Units that can be sold in the horizon: stock plus the open orders likely to arrive."""
    arriving = (horizon_weeks / lead_time_weeks).clip(upper=1.0)
    return on_hand + on_order * arriving


def data_quality_flags(snapshot: pd.DataFrame, as_of: pd.Timestamp) -> pd.Series:
    """Text flag for products whose inputs are too thin to price automatically."""
    age = (as_of - pd.to_datetime(snapshot["competitor_last_seen"])).dt.days
    flags = pd.Series("", index=snapshot.index)
    flags[snapshot["units_13w"].fillna(0) < 5] = "almost no recent sales"
    flags[age > STALE_DAYS] = "competitor prices are stale"
    flags[snapshot["competitor_count"] < MIN_COMPETITORS] = "too few competitor prices"
    return flags


def build_inputs(
    snapshot: pd.DataFrame,
    forecast: pd.DataFrame,
    elasticities: pd.DataFrame,
    price_range: pd.DataFrame,
    relative_error: dict[str, float],
    as_of: pd.Timestamp,
    horizon_weeks: int = 4,
) -> pd.DataFrame:
    """Join every source into the frame :func:`optimize_prices` expects.

    Args:
        forecast: product_id, region_id, week_start, forecast_units.
        price_range: product_id, min_observed_price, max_observed_price and usual_margin, all
            from the past year.
    """
    first_weeks = np.sort(forecast["week_start"].unique())[:horizon_weeks]
    base = (
        forecast[forecast["week_start"].isin(first_weeks)]
        .groupby("product_id")["forecast_units"]
        .sum()
        * horizon_weeks
        / len(first_weeks)
    )
    columns = ["product_id", "elasticity", "std_error", "reliability", "cross_elasticity"]
    merged = snapshot.merge(elasticities[columns], on="product_id").merge(
        price_range, on="product_id"
    )
    merged["base_units"] = merged["product_id"].map(base).fillna(0.0)
    merged["current_price"] = merged["list_price"]
    merged["reference_price"] = usual_margin_price(merged["unit_cost"], merged["usual_margin"])
    merged["available_units"] = available_supply(
        merged["on_hand"], merged["on_order"], merged["lead_time_weeks"], horizon_weeks
    )
    merged["demand_error"] = demand_error_for(merged["base_units"], relative_error)
    merged["data_quality_flag"] = data_quality_flags(merged, as_of)
    return merged
