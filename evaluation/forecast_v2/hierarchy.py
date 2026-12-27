"""Forecasts for products, categories and the whole business, and ways to make them agree."""

from __future__ import annotations

import numpy as np
import pandas as pd

from evaluation.forecast_v2.smoothing import smoothing

HORIZON = 4


def _aggregate_forecast(units: np.ndarray) -> np.ndarray:
    """Top-level forecast: smoothed level times half of last year's move in the same weeks."""
    level = smoothing(units, 0.2)
    start = units.shape[1] - 52
    if start < 13:
        return level
    before = units[:, start - 13 : start].mean(1)
    lift = units[:, start : start + HORIZON].mean(1) / np.maximum(before, 1e-9)
    return level * np.sqrt(np.clip(lift, 0.3, 3.0))


def reconcile(product: pd.Series, group: pd.Series, units: pd.DataFrame) -> pd.DataFrame:
    """Product forecasts scaled to agree with a forecast made higher up.

    ``average`` meets halfway (geometric mean) between the product sum and the higher forecast.
    """
    group = group.reindex(product.index)
    sums = product.groupby(group).sum()
    table = units.loc[product.index].groupby(group).sum()
    by_group = pd.Series(_aggregate_forecast(table.to_numpy(float)), index=table.index)
    total = _aggregate_forecast(units.loc[product.index].sum().to_numpy(float)[None, :])[0]
    ratio = by_group / sums.where(sums > 0)
    return pd.DataFrame(
        {
            "bottom-up": product,
            "top-down": product * total / product.sum(),
            "middle-out": product * group.map(ratio).fillna(1.0),
            "average": product * np.sqrt(total / product.sum()),
        }
    )


def level_scores(rows: pd.DataFrame, methods: list[str]) -> pd.DataFrame:
    """WAPE and bias per level. ``rows``: sku, group, origin, actual and one column per method."""
    levels = {
        "product": ["origin", "sku"], "category": ["origin", "group"], "business": ["origin"]
    }  # fmt: skip
    out = []
    for level, keys in levels.items():
        table = rows.groupby(keys)[["actual", *methods]].sum()
        for method in methods:
            error = table[method] - table["actual"]
            out.append(
                {"level": level, "method": method,
                 "wape": error.abs().sum() / table["actual"].sum(),
                 "bias": error.sum() / table["actual"].sum()}
            )  # fmt: skip
    return pd.DataFrame(out)
