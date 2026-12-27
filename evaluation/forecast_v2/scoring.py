"""Accuracy measures and the uncertainty of a difference between two forecasts."""

from __future__ import annotations

import numpy as np
import pandas as pd

from pricepilot.forecasting.training import forecast_metrics

HORIZON = 4


def naive_scale(units: pd.DataFrame) -> pd.Series:
    """MASE scale: average change between neighbouring four-week totals over the past year."""
    recent = units.iloc[:, -52:].to_numpy(float)
    recent = recent[:, recent.shape[1] % HORIZON :]
    totals = recent.reshape(len(recent), -1, HORIZON).sum(axis=2)
    change = np.abs(np.diff(totals, axis=1)).mean(axis=1)
    return pd.Series(np.maximum(change, 1.0), index=units.index)


def score(rows: pd.DataFrame, forecast: str, actual: str = "actual") -> dict[str, float]:
    """WAPE, bias, MAE, RMSE and MASE over product totals of four weeks."""
    out = forecast_metrics(rows[actual].to_numpy(), rows[forecast].to_numpy())
    if "scale" in rows:
        out["mase"] = float(((rows[forecast] - rows[actual]).abs() / rows["scale"]).mean())
    return out


def compare(
    rows: pd.DataFrame, new: str, old: str, actual: str = "actual", draws: int = 2000, seed: int = 0
) -> dict[str, float]:
    """Paired difference in WAPE, new minus old, with two 95% intervals.

    ``products`` redraws products with all their periods, because errors of one product are
    related over time. ``periods`` redraws whole periods as well, because all products of a period
    share its luck. With few periods the second interval is wide and itself uncertain.
    """
    rng = np.random.default_rng(seed)
    gap = (rows[new] - rows[actual]).abs() - (rows[old] - rows[actual]).abs()
    table = pd.DataFrame({"sku": rows["sku"], "origin": rows["origin"], "gap": gap,
                          "units": rows[actual]})  # fmt: skip
    gaps = table.pivot(index="sku", columns="origin", values="gap").fillna(0).to_numpy()
    units = table.pivot(index="sku", columns="origin", values="units").fillna(0).to_numpy()
    n, periods = gaps.shape
    by_product, by_both = np.empty(draws), np.empty(draws)
    for i in range(draws):
        times = np.bincount(rng.integers(0, n, n), minlength=n)
        g, u = times @ gaps, times @ units
        by_product[i] = g.sum() / u.sum()
        pick = rng.integers(0, periods, periods)
        by_both[i] = g[pick].sum() / u[pick].sum()
    per_period = gaps.sum(axis=0) / units.sum(axis=0)
    old_error = (rows[old] - rows[actual]).abs().sum()
    low, high = np.quantile(by_product, [0.025, 0.975])
    low_t, high_t = np.quantile(by_both, [0.025, 0.975])
    return {
        "difference": float(gaps.sum() / units.sum()),
        "relative": float(gaps.sum() / old_error),
        "low_products": float(low), "high_products": float(high),
        "low_periods": float(low_t), "high_periods": float(high_t),
        "periods_better": int((per_period < 0).sum()), "periods": periods,
    }  # fmt: skip
