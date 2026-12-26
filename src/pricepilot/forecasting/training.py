"""Rolling-origin evaluation, model selection, final training and live forecasts."""

from __future__ import annotations

import json
import logging
import pickle
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from pricepilot.forecasting.features import FEATURES, HORIZON, add_future_weeks, build_features
from pricepilot.forecasting.models import CANDIDATES, Forecaster, LearnedForecast

logger = logging.getLogger(__name__)

TEST_WEEKS = 13
FOLDS = 4
SIMPLICITY_TOLERANCE = 0.01  # a complex model must beat a simpler one by more than 1% of WAPE


def forecast_metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    """MAE, RMSE, WAPE and bias. WAPE and bias are relative to total actual units."""
    actual, predicted = np.asarray(actual, dtype=float), np.asarray(predicted, dtype=float)
    error = predicted - actual
    total = actual.sum()
    return {
        "mae": float(np.abs(error).mean()),
        "rmse": float(np.sqrt((error**2).mean())),
        "wape": float(np.abs(error).sum() / total) if total else float("nan"),
        "bias": float(error.sum() / total) if total else float("nan"),
    }


def four_week_metrics(scored: pd.DataFrame) -> dict[str, float]:
    """Accuracy at the grain pricing decisions use: product totals over four-week blocks."""
    block = (scored["week_start"] - scored["week_start"].min()).dt.days // 28
    totals = scored.groupby([scored["product_id"], block])[["units", "prediction"]].sum()
    return forecast_metrics(totals["units"], totals["prediction"])


@dataclass(frozen=True)
class ForecastResults:
    """Selected model with the evidence behind the choice."""

    model_name: str
    model: Forecaster
    comparison: pd.DataFrame  # one row per model: cross-validation and test metrics
    folds: pd.DataFrame  # one row per model and fold
    test_predictions: pd.DataFrame
    importance: pd.DataFrame
    relative_error: dict[str, float]  # 4-week product forecast error by volume tier
    trained_through: pd.Timestamp


def _fit_predict(
    name: str, train: pd.DataFrame, score: pd.DataFrame
) -> tuple[Forecaster, np.ndarray]:
    model = CANDIDATES[name]().fit(train, train["units"].to_numpy(dtype=float))
    return model, model.predict(score)


def _origin_split(
    frame: pd.DataFrame, start: pd.Timestamp, weeks: int
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Train strictly before ``start``; score the next ``weeks`` weeks."""
    data = frame[frame["trainable"]]
    train = data[data["week_start"] < start]
    end = start + pd.Timedelta(weeks=weeks)
    return train, data[(data["week_start"] >= start) & (data["week_start"] < end)]


def select_model(cv_wape: pd.Series) -> str:
    """Pick the simplest model whose CV error is within tolerance of the best."""
    limit = cv_wape.min() * (1 + SIMPLICITY_TOLERANCE)
    return next(name for name in CANDIDATES if name in cv_wape and cv_wape[name] <= limit)


def train_and_select(panel: pd.DataFrame, models: list[str] | None = None) -> ForecastResults:
    """Compare candidates by rolling-origin CV, then score the untouched test period once."""
    frame = build_features(panel)
    names = models or list(CANDIDATES)
    weeks = np.sort(frame.loc[frame["units"].notna(), "week_start"].unique())
    test_start = pd.Timestamp(weeks[-TEST_WEEKS])

    fold_rows = []
    for fold in range(FOLDS):
        start = test_start - pd.Timedelta(weeks=HORIZON * (FOLDS - fold))
        train, valid = _origin_split(frame, start, HORIZON)
        for name in names:
            _, prediction = _fit_predict(name, train, valid)
            metrics = forecast_metrics(valid["units"], prediction)
            fold_rows.append({"model": name, "fold": fold + 1, "origin": start, **metrics})
    folds = pd.DataFrame(fold_rows)
    cv = folds.groupby("model")[["mae", "rmse", "wape", "bias"]].mean()
    selected = select_model(cv["wape"])

    train, test = _origin_split(frame, test_start, TEST_WEEKS)
    rows, fitted, predictions = [], {}, {}
    for name in names:
        fitted[name], predictions[name] = _fit_predict(name, train, test)
        weekly = forecast_metrics(test["units"], predictions[name])
        monthly = four_week_metrics(test.assign(prediction=predictions[name]))
        rows.append(
            {
                "model": name,
                **{f"cv_{k}": v for k, v in cv.loc[name].items()},
                **{f"test_{k}": v for k, v in weekly.items()},
                "test_wape_4w": monthly["wape"],
                "selected": name == selected,
            }
        )
    comparison = pd.DataFrame(rows)
    scored = test.assign(prediction=predictions[selected])
    logger.info("forecast model selected", extra={"model": selected})

    everything = frame[frame["trainable"]]
    final = CANDIDATES[selected]().fit(everything, everything["units"].to_numpy(dtype=float))
    return ForecastResults(
        model_name=selected,
        model=final,
        comparison=comparison,
        folds=folds,
        test_predictions=scored[
            ["product_id", "region_id", "week_start", "units", "prediction", "is_stockout"]
        ].reset_index(drop=True),
        importance=permutation_importance(fitted[selected], test),
        relative_error=relative_error_by_volume(scored),
        trained_through=pd.Timestamp(weeks[-1]),
    )


def relative_error_by_volume(scored: pd.DataFrame) -> dict[str, float]:
    """Robust spread of log(actual / forecast) for four-week product totals, by volume tier.

    The pricing engine uses it as baseline-demand uncertainty.
    """
    block = (scored["week_start"] - scored["week_start"].min()).dt.days // 28
    totals = scored.groupby([scored["product_id"], block])[["units", "prediction"]].sum()
    totals = totals[totals["prediction"] > 0]
    log_ratio = np.log((totals["units"] + 0.5) / (totals["prediction"] + 0.5))
    tier = pd.cut(totals["prediction"], [0, 10, 40, np.inf], labels=["low", "mid", "high"])
    spread = log_ratio.groupby(tier, observed=False).agg(
        lambda x: (x.quantile(0.84) - x.quantile(0.16)) / 2 if len(x) > 10 else np.nan
    )
    return {k: float(v) for k, v in spread.fillna(log_ratio.std()).items()}


def permutation_importance(
    model: Forecaster, test: pd.DataFrame, max_rows: int = 20_000
) -> pd.DataFrame:
    """Rise in WAPE when one feature is shuffled. Works for any model."""
    if not isinstance(model, LearnedForecast):
        return pd.DataFrame(columns=["feature", "wape_increase"])
    rng = np.random.default_rng(0)
    sample = test.sample(min(len(test), max_rows), random_state=0)
    base = forecast_metrics(sample["units"], model.predict(sample))["wape"]
    rows = []
    for feature in FEATURES:
        shuffled = sample.copy()
        shuffled[feature] = sample[feature].to_numpy()[rng.permutation(len(sample))]
        wape = forecast_metrics(sample["units"], model.predict(shuffled))["wape"]
        rows.append({"feature": feature, "wape_increase": wape - base})
    return pd.DataFrame(rows).sort_values("wape_increase", ascending=False, ignore_index=True)


def shap_summary(model: LearnedForecast, sample: pd.DataFrame) -> pd.DataFrame:
    """Mean absolute SHAP value per feature, using XGBoost's exact built-in TreeSHAP."""
    import xgboost as xgb

    transform, booster = model.estimator[:-1], model.estimator[-1].get_booster()
    matrix = transform.transform(sample[FEATURES])
    contributions = booster.predict(xgb.DMatrix(matrix), pred_contribs=True)[:, :-1]
    names = transform.get_feature_names_out()
    return pd.DataFrame(
        {"feature": names, "mean_abs_shap": np.abs(contributions).mean(axis=0)}
    ).sort_values("mean_abs_shap", ascending=False, ignore_index=True)


def forecast_next_weeks(model: Forecaster, panel: pd.DataFrame) -> pd.DataFrame:
    """Forecast the next four weeks at today's list price with no promotion."""
    frame = build_features(add_future_weeks(panel))
    future = frame[frame["units"].isna()].copy()
    future["forecast_units"] = model.predict(future)
    return future[["product_id", "region_id", "week_start", "forecast_units"]].reset_index(
        drop=True
    )


def save_model(results: ForecastResults, directory: Path) -> Path:
    """Persist the fitted model beside a readable metadata file."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "demand_forecast.pkl"
    path.write_bytes(pickle.dumps(results.model))
    metadata = {
        "model": results.model_name,
        "trained_through": str(results.trained_through.date()),
        "saved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "horizon_weeks": HORIZON,
        "features": FEATURES,
        "selection_rule": f"simplest model within {SIMPLICITY_TOLERANCE:.0%} of the best CV WAPE",
        "comparison": results.comparison.round(4).to_dict(orient="records"),
        "relative_error": results.relative_error,
        "data": "synthetic",
    }
    (directory / "demand_forecast.json").write_text(json.dumps(metadata, indent=2, default=str))
    return path


def load_model(directory: Path) -> Forecaster:
    """Load the model saved by :func:`save_model` on this machine."""
    return pickle.loads((directory / "demand_forecast.pkl").read_bytes())
