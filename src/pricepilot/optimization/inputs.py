"""Assemble optimizer inputs from the product snapshot, forecast and elasticity estimates."""

from __future__ import annotations

import numpy as np
import pandas as pd

from pricepilot.econometrics.elasticity import PRIOR_MEAN, PRIOR_SD

MIN_COMPETITORS = 2
STALE_DAYS = 21
STALE, TOO_FEW = "competitor prices are stale", "too few competitor prices"
RIVAL_DOUBTS = (STALE, TOO_FEW)


_AMOUNTS = (
    "competitor_avg_price", "competitor_min_price", "on_hand", "on_order", "price_floor",
    "units_13w", "cost_at_last_price", "return_rate", "fee_rate", "price_realization",
    "lowest_realization",
)  # fmt: skip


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
    if (snapshot["competitor_count"] > 0).any():  # otherwise the business tracks no rivals
        flags[age > STALE_DAYS] = STALE
        flags[snapshot["competitor_count"] < MIN_COMPETITORS] = TOO_FEW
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
        price_range: product_id, min_observed_price, max_observed_price, usual_margin and
            usual_cost, all from the past year.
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
    merged = snapshot.merge(elasticities[columns], on="product_id", how="left").merge(
        price_range, on="product_id", how="left"
    )
    # A column without any value, such as rivals' prices when none are tracked, arrives as text.
    amounts = merged.columns.intersection(_AMOUNTS)
    merged[amounts] = merged[amounts].apply(pd.to_numeric).astype(float)
    new = merged["elasticity"].isna()  # launched after the last training
    merged[["elasticity", "std_error"]] = merged[["elasticity", "std_error"]].fillna(
        {"elasticity": PRIOR_MEAN, "std_error": PRIOR_SD}
    )
    merged["cross_elasticity"] = merged["cross_elasticity"].fillna(0.0)
    merged["reliability"] = merged["reliability"].fillna("low")
    merged["base_units"] = merged["product_id"].map(base).fillna(0.0)
    merged["current_price"] = merged["list_price"]
    merged["reference_price"] = usual_margin_price(merged["unit_cost"], merged["usual_margin"])
    merged["available_units"] = available_supply(
        merged["on_hand"], merged["on_order"], merged["lead_time_weeks"], horizon_weeks
    )
    merged["demand_error"] = demand_error_for(merged["base_units"], relative_error)
    merged["data_quality_flag"] = data_quality_flags(merged, as_of).mask(
        new, "new product without a demand estimate"
    )
    return merged
