"""Direct four-week demand forecast: one model for all products.

The original models forecast each week from data at least four weeks old. This one forecasts the
four-week total from everything known at the origin, and keeps two answers apart:

- ``median``: the amount demand is as likely to exceed as to miss. Lowest absolute error, but its
  sum is too low, because demand is skewed by rare large orders.
- ``mean``: expected demand. Higher absolute error, close to unbiased. Profit, revenue and stock
  calculations need this one.

It is an addition. The pricing pipeline keeps using :mod:`pricepilot.forecasting.training`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

HORIZON = 4
WINDOWS = (1, 2, 4, 8, 13, 26, 52)
MIN_AGE = 8  # weeks of history a training row needs

# Features measured in units. The model sees them relative to the size of the product.
IN_UNITS = (
    *(f"mean_{w}" for w in WINDOWS),
    "ewma_fast", "ewma_slow", "median_13", "max_13", "std_13", "std_26", "last_year_units",
    "regular_mean_13", "order_mean", "order_median", "order_max", "bulk_size",
    "units_per_customer",
)  # fmt: skip


def _ratio(top: Any, bottom: Any, low: float = 0.1, high: float = 10.0) -> Any:
    return (top / bottom.where(bottom > 0)).clip(low, high)


def history_features(
    units: pd.DataFrame, price: pd.DataFrame | None = None, group: pd.Series | None = None
) -> pd.DataFrame:
    """What the weekly history says about every product on the Monday after its last column.

    Args:
        units: Products by consecutive weeks, zero when nothing sold. It must hold nothing that was
            unknown on that Monday.
        price: Same shape, the price in force each week.
        group: Category of each product. Its trend helps products with little history.
    """
    u = units.to_numpy(float)
    weeks = u.shape[1]
    sold = u > 0
    first = np.where(sold.any(1), sold.argmax(1), weeks)
    age = np.maximum(weeks - first, 1)
    index = units.index
    f: dict[str, np.ndarray] = {}
    for w in WINDOWS:  # a product younger than the window is averaged over its own life
        f[f"mean_{w}"] = u[:, -w:].sum(1) / np.minimum(age, w)
    decay = np.arange(weeks)[::-1]
    for name, alpha in (("fast", 0.3), ("slow", 0.08)):
        weight = (1 - alpha) ** decay * (np.arange(weeks) >= first[:, None])
        f[f"ewma_{name}"] = (u * weight).sum(1) / np.maximum(weight.sum(1), 1e-9)
    f["median_13"], f["max_13"] = np.median(u[:, -13:], 1), u[:, -13:].max(1)
    f["std_13"], f["std_26"] = u[:, -13:].std(1), u[:, -26:].std(1)
    f["zero_share_13"], f["zero_share_52"] = 1 - sold[:, -13:].mean(1), 1 - sold[:, -52:].mean(1)
    f["weeks_since_sale"] = np.where(sold.any(1), sold[:, ::-1].argmax(1), weeks)
    f["age"] = age
    count = sold.sum(1)
    size = u.sum(1) / np.maximum(count, 1)
    f["interval"] = age / np.maximum(count, 1)  # average demand interval
    spread = np.where(sold, (u - size[:, None]) ** 2, 0).sum(1) / np.maximum(count, 1)
    f["size_cv2"] = spread / np.maximum(size, 1e-9) ** 2
    out = pd.DataFrame(f, index=index)
    out["trend_4_13"] = _ratio(out["mean_4"], out["mean_13"])
    out["trend_13_26"] = _ratio(out["mean_13"], out["mean_26"])
    out["trend_13_52"] = _ratio(out["mean_13"], out["mean_52"])

    def last_year(block: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Demand in the target weeks a year ago, its lift over the weeks before, the change."""
        if weeks < 52 + 2 * HORIZON:
            nothing = np.full(len(block), np.nan)
            return nothing, nothing, nothing
        s = weeks - 52
        same = block[:, s : s + HORIZON].mean(1)
        around = block[:, max(s - 1, 0) : s + HORIZON + 1].mean(1)
        before = block[:, max(s - 13, 0) : s].mean(1)
        before = np.where(before > 0, before, np.nan)
        change = np.clip(block[:, -13:].mean(1) / before, 0.1, 10)
        return same, np.clip(around / before, 0.1, 10), change

    out["last_year_units"], out["last_year_lift"], out["year_change"] = last_year(u)
    total = u.sum(0, keepdims=True)
    _, lift, change = last_year(total)
    out["all_lift"], out["all_change"] = lift[0], change[0]
    out["all_trend"] = total[:, -4:].mean() / max(total[:, -13:].mean(), 1e-9)
    if group is not None:
        label = group.reindex(index).fillna("other").astype(str)
        table = pd.DataFrame(u, index=label.to_numpy()).groupby(level=0).sum()
        t = table.to_numpy()
        trend = np.clip(t[:, -4:].mean(1) / np.maximum(t[:, -13:].mean(1), 1e-9), 0.1, 10)
        for name, value in (("group_trend", trend), ("group_lift", last_year(t)[1])):
            out[name] = label.map(pd.Series(value, index=table.index)).to_numpy(float)
    if price is not None:
        p = pd.DataFrame(np.log(price.reindex(index).to_numpy(float)), index=index)
        out["log_price"] = p.iloc[:, -1]
        out["price_change"] = out["log_price"] - p.iloc[:, -13:].mean(axis=1)
        out["price_std"] = p.iloc[:, -52:].std(axis=1)
    return out


def calendar_features(origin: pd.Timestamp) -> dict[str, float]:
    """Facts about the four target weeks that are known in advance."""
    days = pd.date_range(origin, periods=7 * HORIZON, freq="D")
    christmas = pd.Timestamp(year=int(days[-1].year), month=12, day=25)
    closed = ((days.month == 12) & (days.day >= 24)) | ((days.month == 1) & (days.day <= 3))
    middle = days[14].day_of_year / 365.25 * 2 * np.pi
    return {
        "weeks_to_christmas": float(np.clip((christmas - origin).days / 7, -1, 52)),
        "closed_days": float(closed.sum()),
        "season_sin": float(np.sin(middle)),
        "season_cos": float(np.cos(middle)),
    }


def demand_level(features: pd.DataFrame) -> pd.Series:
    """Rough four-week demand, at least one unit. Everything is modelled relative to it."""
    level = (features["mean_4"] + features["mean_13"] + features["mean_26"]) / 3 * HORIZON
    return level.clip(lower=1.0)


def relative_inputs(features: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Model inputs: features in units become multiples of the product's own level."""
    level = demand_level(features)
    x = features[columns].astype(float)
    for name in set(columns) & set(IN_UNITS):
        x[name] = x[name] / level * HORIZON
    x["log_level"] = np.log(level)
    return x


def demand_pattern(features: pd.DataFrame) -> pd.Series:
    """Syntetos-Boylan class from the average demand interval and the variation of sale sizes."""
    often, steady = features["interval"] < 1.32, features["size_cv2"] < 0.49
    names = np.select(
        [often & steady, often, steady], ["smooth", "erratic", "intermittent"], "lumpy"
    )
    return pd.Series(names, index=features.index)


@dataclass
class DirectForecaster:
    """Gradient-boosted trees on the ratio of four-week demand to the product's recent level.

    Weighting each ratio by a power of the level moves training between "every product counts the
    same" (0) and "every unit counts the same" (1).
    """

    columns: list[str]
    weight_power: float = 0.5
    mean_cap: float = 10.0  # expected demand reads a ratio above this as this
    settings: dict[str, Any] = field(
        default_factory=lambda: {
            "learning_rate": 0.05,
            "min_samples_leaf": 400,
            "l2_regularization": 5.0,
            "max_features": 0.5,
            "early_stopping": False,
            "random_state": 7,
        }
    )

    def fit(self, features: pd.DataFrame, units: pd.Series) -> DirectForecaster:
        """Train on past origins. ``units`` is what was sold in the four weeks after each."""
        keep = (features["age"] >= MIN_AGE) & (features["mean_26"] > 0)
        features, units = features[keep], units[keep]
        level = demand_level(features)
        x, ratio, weight = (
            relative_inputs(features, self.columns),
            units / level,
            level**self.weight_power,
        )
        self._median = HistGradientBoostingRegressor(
            loss="absolute_error", max_iter=300, max_leaf_nodes=31, **self.settings
        ).fit(x, ratio, sample_weight=weight)
        # Expected demand in two stages: does the product sell at all, and how much if it does.
        small = {**self.settings, "max_leaf_nodes": 15}
        sells = (ratio > 0).to_numpy()
        self._sells = None
        if not sells.all():
            self._sells = HistGradientBoostingClassifier(max_iter=150, **small).fit(x, sells)
        self._size = HistGradientBoostingRegressor(loss="gamma", max_iter=100, **small).fit(
            x[sells], ratio[sells].clip(upper=self.mean_cap), sample_weight=weight[sells]
        )
        return self

    def predict(self, features: pd.DataFrame) -> pd.DataFrame:
        """Units in the next four weeks: columns ``median`` and ``mean``."""
        level = demand_level(features)
        x = relative_inputs(features, self.columns)
        chance = 1.0 if self._sells is None else self._sells.predict_proba(x)[:, 1]
        return pd.DataFrame(
            {
                "median": self._median.predict(x).clip(min=0) * level,
                "mean": chance * self._size.predict(x) * level,
            },
            index=features.index,
        )
