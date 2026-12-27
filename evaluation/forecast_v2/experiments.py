"""Every alternative that was tried, as functions of one training and one scoring table.

``train`` has a column ``y``: units sold in the four weeks after each row's origin, as known when
the forecast is made. A function returns the four-week forecast for every row of ``test``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from importlib.util import find_spec

import numpy as np
import pandas as pd
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
    RandomForestRegressor,
)
from sklearn.linear_model import PoissonRegressor, QuantileRegressor, TweedieRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from evaluation.forecast_v2.features import FEATURE_GROUPS, WEEKLY_GROUPS, columns
from evaluation.forecast_v2.smoothing import croston, sba, smoothing, tsb
from pricepilot.forecasting.direct import (
    DirectForecaster,
    demand_level,
    demand_pattern,
    relative_inputs,
)

Experiment = Callable[[pd.DataFrame, pd.DataFrame], np.ndarray]
ALL = columns()
BASE = DirectForecaster(ALL)
TREES = {**BASE.settings, "max_iter": 300, "max_leaf_nodes": 31}
SIMPLE = ["level", "variation", "trend", "last year"]


def baselines(units: pd.DataFrame) -> pd.DataFrame:
    """Simple forecasts, from the weekly history alone."""
    u = units.to_numpy(float)
    weeks = u.shape[1]
    recent, start = u[:, -13:].mean(1), weeks - 52
    out = {"last four weeks": u[:, -4:].sum(1), "13-week average": recent * 4}
    if start >= 0:
        same, around = u[:, start : start + 4].sum(1), u[:, max(start - 1, 0) : start + 5].mean(1)
        out["same weeks last year"] = same
        out["seasonal average"] = 2 * recent + 2 * around
    for a in (0.05, 0.1, 0.2, 0.3):
        out[f"exponential smoothing {a}"] = smoothing(u, a)
    for a in (0.1, 0.2):
        out[f"Croston {a}"], out[f"SBA {a}"] = croston(u, a), sba(u, a)
        for b in (0.1, 0.2):
            out[f"TSB {a}/{b}"] = tsb(u, a, b)
    return pd.DataFrame(out, index=units.index)


def _direct(name: str, **changes) -> Experiment:
    def run(train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
        model = replace(BASE, **changes).fit(train, train["y"])
        return model.predict(test)[name].to_numpy()

    return run


def _ready(train: pd.DataFrame, test: pd.DataFrame):
    level, scale = demand_level(train), demand_level(test).to_numpy()
    x, z = relative_inputs(train, ALL), relative_inputs(test, ALL)
    return x, train["y"] / level, np.sqrt(level), z, scale


def _boost(x, y, weight, z, loss="absolute_error", **changes) -> np.ndarray:
    model = HistGradientBoostingRegressor(loss=loss, **{**TREES, **changes})
    return model.fit(x, y, sample_weight=weight).predict(z).clip(min=0)


def _chance(x, happened, z) -> np.ndarray:
    model = HistGradientBoostingClassifier(**{**TREES, "max_iter": 150, "max_leaf_nodes": 15})
    return model.fit(x, happened).predict_proba(z)[:, 1]


def quantile(q: float) -> Experiment:
    def run(train, test):
        x, y, w, z, scale = _ready(train, test)
        return _boost(x, y, w, z, "quantile", quantile=q) * scale

    return run


def by_pattern(share: float) -> Experiment:
    """A model per demand pattern, mixed with the model for all products."""

    def run(train, test):
        x, y, w, z, scale = _ready(train, test)
        out = _boost(x, y, w, z)
        a, b = demand_pattern(train).to_numpy(), demand_pattern(test).to_numpy()
        for name in np.unique(b):
            mine, theirs = a == name, b == name
            if mine.sum() >= 3000:  # a small group keeps the model for all products
                own = _boost(x[mine], y[mine], w[mine], z[theirs])
                out[theirs] = share * own + (1 - share) * out[theirs]
        return out * scale

    return run


def two_stage_median(train, test):
    """First: does it sell at all? Then: how much, if it does."""
    x, y, w, z, scale = _ready(train, test)
    sells = (y > 0).to_numpy()
    likely = _chance(x, sells, z) > 0.5
    return np.where(likely, _boost(x[sells], y[sells], w[sells], z), 0) * scale


def one_stage_mean(train, test):
    x, y, w, z, scale = _ready(train, test)
    small = {"max_iter": 100, "max_leaf_nodes": 15}
    return _boost(x, y.clip(upper=BASE.mean_cap), w, z, "poisson", **small) * scale


def bulk(share: float) -> Experiment:
    """Regular demand plus ``share`` of the chance times the size of unusually large orders."""

    def run(train, test):
        x, _, w, z, scale = _ready(train, test)
        level = demand_level(train)
        out = _boost(x, train["y_regular"] / level, w, z) * scale
        if share:
            large = (train["y_bulk"] > 0).to_numpy()
            size = np.log(train.loc[large, "y_bulk"] / level[large])
            small = {"max_iter": 100, "max_leaf_nodes": 15, "min_samples_leaf": 100}
            model = HistGradientBoostingRegressor(**{**TREES, **small}).fit(x[large], size)
            out = out + share * _chance(x, large, z) * np.exp(model.predict(z).clip(0, 4)) * scale
        return out

    return run


def weekly(loss: str) -> Experiment:
    """Forecast each of the four weeks and add them up."""

    def run(train, test):
        x, _, w, z, scale = _ready(train, test)
        level = demand_level(train)
        weeks = range(1, 5)
        long = pd.concat([x.assign(week=i) for i in weeks], ignore_index=True)
        y = np.concatenate([(train[f"y_week{i}"] * 4 / level) for i in weeks])
        if loss == "poisson":
            y = y.clip(max=4 * BASE.mean_cap)
        model = HistGradientBoostingRegressor(loss=loss, **TREES)
        model.fit(long, y, sample_weight=np.tile(w, 4))
        return sum(model.predict(z.assign(week=i)).clip(min=0) for i in weeks) / 4 * scale

    return run


def linear(kind: str) -> Experiment:
    """Regularised linear models. Skewed inputs are logged and gaps get the training median."""

    def run(train, test):
        x, y, w, z, scale = _ready(train, test)
        if kind == "quantile":  # a linear program: a sample keeps it affordable
            pick = np.random.default_rng(0).choice(len(x), min(len(x), 12_000), replace=False)
            x, y, w = x.iloc[pick], y.iloc[pick], w.iloc[pick]
        skewed = [c for c in x if x[c].min() >= 0 and x[c].max() > 5 and c != "log_level"]
        x, z = (frame.assign(**{c: np.log(frame[c] + 0.1) for c in skewed}) for frame in (x, z))
        gaps = x.median().fillna(0)
        x, z = x.fillna(gaps), z.fillna(gaps)
        y = y.clip(upper=50)
        if kind == "negative binomial":
            import statsmodels.api as sm

            scaler = StandardScaler().fit(x)
            a, b = (np.c_[np.ones(len(d)), scaler.transform(d).clip(-4, 4)] for d in (x, z))
            level = demand_level(train).to_numpy()
            family = sm.families.NegativeBinomial(alpha=1.0)
            model = sm.GLM(train["y"].to_numpy(), a, family=family, offset=np.log(level))
            weights = np.asarray(model.fit_regularized(alpha=1e-3, L1_wt=0.0).params)
            return np.exp((b @ weights).clip(-4, np.log(10))) * scale
        models = {
            "poisson": PoissonRegressor(alpha=1e-2, max_iter=500),
            "tweedie": TweedieRegressor(power=1.5, alpha=1e-2, link="log", max_iter=500),
            "quantile": QuantileRegressor(quantile=0.5, alpha=1e-4),
        }
        model = make_pipeline(StandardScaler(), models[kind])
        step = model.steps[-1][0]
        model.fit(x, y, **{f"{step}__sample_weight": w / w.mean()})
        return model.predict(z).clip(0, 10) * scale

    return run


def forest(train, test):
    x, y, w, z, scale = _ready(train, test)
    gaps = x.median().fillna(0)
    model = RandomForestRegressor(
        150, min_samples_leaf=20, max_features=0.4, max_samples=0.3, n_jobs=2, random_state=7
    )
    model.fit(x.fillna(gaps), np.log1p(y), sample_weight=w)
    return np.expm1(model.predict(z.fillna(gaps))) * scale


def other_library(name: str) -> Experiment:
    """The same median model in XGBoost, LightGBM or CatBoost."""

    def run(train, test):
        x, y, w, z, scale = _ready(train, test)
        if name == "xgboost":
            from xgboost import XGBRegressor

            model = XGBRegressor(
                objective="reg:absoluteerror", n_estimators=300, learning_rate=0.05, max_depth=6,
                min_child_weight=100, subsample=0.7, colsample_bytree=0.5, reg_lambda=5,
                n_jobs=2, random_state=7,
            )  # fmt: skip
        elif name == "lightgbm":
            from lightgbm import LGBMRegressor

            model = LGBMRegressor(
                objective="l1", n_estimators=300, learning_rate=0.05, num_leaves=31,
                min_child_samples=400, subsample=0.7, subsample_freq=1, colsample_bytree=0.5,
                reg_lambda=5, n_jobs=2, random_state=7, verbose=-1,
            )  # fmt: skip
        else:
            from catboost import CatBoostRegressor

            model = CatBoostRegressor(
                loss_function="MAE", iterations=300, learning_rate=0.08, depth=6, l2_leaf_reg=5,
                thread_count=2, random_seed=7, verbose=0, allow_writing_files=False,
            )  # fmt: skip
        model.fit(x, y, sample_weight=w / w.mean())
        return model.predict(z).clip(min=0) * scale

    return run


def _without(group: str) -> list[str]:
    return columns([g for g in FEATURE_GROUPS if g != group])


STAGES: dict[str, dict[str, Experiment]] = {
    # Settings: compared on the first four validation periods only.
    "settings": {
        "chosen settings": _direct("median"),
        **{
            f"{key} = {value}": _direct("median", settings={**BASE.settings, key: value})
            for key, values in {
                "learning_rate": (0.03, 0.1), "min_samples_leaf": (100, 1000),
                "l2_regularization": (0.0, 50.0), "max_features": (0.25, 1.0),
            }.items()
            for value in values
        },
        "weight_power = 0": _direct("median", weight_power=0.0),
        "weight_power = 1": _direct("median", weight_power=1.0),
        "expected demand, cap 5": _direct("mean", mean_cap=5.0),
        "expected demand, cap 10": _direct("mean"),
        "expected demand, no cap": _direct("mean", mean_cap=1e9),
    },
    "models": {
        "direct median": _direct("median"),
        "two-stage expected demand": _direct("mean"),
        "quantile 0.6": quantile(0.6),
        "linear median regression": linear("quantile"),
        "Poisson regression, direct": linear("poisson"),
        "Tweedie regression, direct": linear("tweedie"),
        "negative binomial": linear("negative binomial"),
        "random forest, direct": forest,
        "XGBoost median": other_library("xgboost"),
        **({"LightGBM median": other_library("lightgbm")} if find_spec("lightgbm") else {}),
        **({"CatBoost median": other_library("catboost")} if find_spec("catboost") else {}),
    },
    "structure": {
        "model per demand pattern": by_pattern(1.0),
        "half own pattern, half global": by_pattern(0.5),
        "two-stage median": two_stage_median,
        "one-stage expected demand": one_stage_mean,
        "regular demand only": bulk(0.0),
        "regular + bulk chance x size": bulk(1.0),
        "regular + half of that": bulk(0.5),
        "sum of weekly medians": weekly("absolute_error"),
        "sum of weekly means": weekly("poisson"),
    },
    "features": {
        "all ten groups": _direct("median", columns=columns(list(FEATURE_GROUPS))),
        **{f"without {g}": _direct("median", columns=_without(g)) for g in FEATURE_GROUPS},
        "simple four": _direct("median", columns=columns(SIMPLE)),
        **{
            f"simple four + {g}": _direct("median", columns=columns([*SIMPLE, g]))
            for g in FEATURE_GROUPS
            if g not in SIMPLE
        },
        "weekly data only": _direct("median", columns=columns(WEEKLY_GROUPS)),
    },
}  # fmt: skip
