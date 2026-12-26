"""Candidate forecasting models behind one small interface, ordered simple to complex."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import PoissonRegressor
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler
from xgboost import XGBRegressor

from pricepilot.forecasting.features import CATEGORICAL_FEATURES, FEATURES

COUNT_FEATURES = [f for f in FEATURES if f.startswith(("lag_", "mean_", "national_"))]
SEASONAL = ["season_sin_1", "season_cos_1", "season_sin_2", "season_cos_2"]


class Forecaster(Protocol):
    """Minimal contract shared by baselines and learned models."""

    def fit(self, frame: pd.DataFrame, target: np.ndarray) -> Forecaster: ...

    def predict(self, frame: pd.DataFrame) -> np.ndarray: ...


class ColumnForecast:
    """Baseline that returns an already-computed column."""

    def __init__(self, column: str) -> None:
        self.column = column

    def fit(self, frame: pd.DataFrame, target: np.ndarray) -> ColumnForecast:
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        return frame[self.column].to_numpy(dtype=float)


class LearnedForecast:
    """A scikit-learn style estimator restricted to the approved feature list."""

    def __init__(self, estimator: Pipeline) -> None:
        self.estimator = estimator

    def fit(self, frame: pd.DataFrame, target: np.ndarray) -> LearnedForecast:
        self.estimator.fit(frame[FEATURES], target)
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        return np.clip(self.estimator.predict(frame[FEATURES]), 0, None)


def _log_counts(values: np.ndarray) -> np.ndarray:
    return np.log(np.asarray(values, dtype=float) + 0.25)


def _category_seasonality(frame: pd.DataFrame) -> np.ndarray:
    """Interact seasonal waves with category-by-region so each segment keeps its own season."""
    segment = frame["category_id"].astype(int) * 10 + frame["region_id"].astype(int)
    dummies = segment.to_numpy()[:, None] == np.array(
        [c * 10 + r for c in range(1, 11) for r in range(1, 5)]
    )
    waves = frame[SEASONAL].to_numpy(dtype=float)
    return np.concatenate([dummies * waves[:, [k]] for k in range(waves.shape[1])], axis=1)


def poisson_regression() -> LearnedForecast:
    """L2-regularised Poisson regression: the interpretable linear benchmark."""
    other = [
        f
        for f in FEATURES
        if f not in COUNT_FEATURES and f not in CATEGORICAL_FEATURES and f not in SEASONAL
    ]
    log_counts = make_pipeline(
        SimpleImputer(strategy="constant", fill_value=0.0),
        FunctionTransformer(_log_counts),
        StandardScaler(),
    )
    transform = ColumnTransformer(
        [
            ("counts", log_counts, COUNT_FEATURES),
            ("other", make_pipeline(SimpleImputer(strategy="median"), StandardScaler()), other),
            ("category", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL_FEATURES),
            (
                "season",
                FunctionTransformer(_category_seasonality),
                [*SEASONAL, "category_id", "region_id"],
            ),
        ],
        sparse_threshold=0,
    )
    model = PoissonRegressor(alpha=1e-3, solver="newton-cholesky", max_iter=100)
    return LearnedForecast(Pipeline([("features", transform), ("model", model)]))


def _tree_features() -> ColumnTransformer:
    numeric = [f for f in FEATURES if f not in CATEGORICAL_FEATURES]
    return ColumnTransformer(
        [
            ("numeric", "passthrough", numeric),
            ("category", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL_FEATURES),
        ],
        sparse_threshold=0,
        verbose_feature_names_out=False,
    )


def random_forest() -> LearnedForecast:
    model = RandomForestRegressor(
        n_estimators=120,
        min_samples_leaf=25,
        max_features=0.4,
        max_samples=0.25,
        n_jobs=-1,
        random_state=7,
    )
    return LearnedForecast(Pipeline([("features", _tree_features()), ("model", model)]))


def xgboost() -> LearnedForecast:
    model = XGBRegressor(
        objective="count:poisson",
        n_estimators=350,
        learning_rate=0.04,
        max_depth=5,
        min_child_weight=30,
        subsample=0.7,
        colsample_bytree=0.6,
        reg_lambda=5.0,
        tree_method="hist",
        random_state=7,
    )
    return LearnedForecast(Pipeline([("features", _tree_features()), ("model", model)]))


# Ordered by complexity: the selection rule prefers earlier entries when accuracy is a tie.
CANDIDATES: dict[str, Callable[[], Forecaster]] = {
    "Seasonal naive": lambda: ColumnForecast("seasonal_naive"),
    "13-week moving average": lambda: ColumnForecast("mean_13"),
    "Poisson regression": poisson_regression,
    "Random forest": random_forest,
    "XGBoost": xgboost,
}
