"""Train the elasticity and forecasting models and record what was learned."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import Connection, Engine, insert, update

from pricepilot.data.ingest import upsert
from pricepilot.database.models import ModelRun
from pricepilot.econometrics.bootstrap import DRAWS, supplier_bootstrap
from pricepilot.econometrics.elasticity import ElasticityResults, estimate_elasticities
from pricepilot.econometrics.panel import load_panel
from pricepilot.forecasting.health import recent_accuracy
from pricepilot.forecasting.training import (
    ForecastResults,
    forecast_next_weeks,
    load_model,
    save_model,
    train_and_select,
)

logger = logging.getLogger(__name__)


def json_safe(value: Any) -> Any:
    """Convert frames, NumPy scalars, timestamps and NaN into plain JSON types."""
    if isinstance(value, pd.DataFrame):
        return [json_safe(row) for row in value.to_dict(orient="records")]
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [json_safe(v) for v in value]
    if isinstance(value, np.generic):
        return json_safe(value.item())
    if isinstance(value, float) and not np.isfinite(value):
        return None
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def record_model_run(
    connection: Connection,
    model_type: str,
    model_name: str,
    trained_through: pd.Timestamp,
    metrics: dict,
    parameters: dict | None = None,
    artifact_path: Path | None = None,
) -> int:
    """Insert a model run, mark it selected and return its id."""
    connection.execute(
        update(ModelRun).where(ModelRun.model_type == model_type).values(is_selected=False)
    )
    statement = insert(ModelRun).values(
        model_type=model_type,
        model_name=model_name,
        trained_through=trained_through.date(),
        is_selected=True,
        metrics=json_safe(metrics),
        parameters=json_safe(parameters or {}),
        artifact_path=str(artifact_path) if artifact_path else None,
    )
    return connection.execute(statement.returning(ModelRun.model_run_id)).scalar_one()


def quote_supplier_interval(specifications: pd.DataFrame, interval: dict) -> pd.DataFrame:
    """Give the preferred specification, the last row, its wider supplier-based interval."""
    quoted = specifications.drop(columns="p_value")
    columns = ["std_error", "ci_low", "ci_high"]
    quoted.loc[quoted.index[-1], columns] = [interval[c] for c in columns]
    return quoted


def store_elasticities(
    engine: Engine, results: ElasticityResults, through: pd.Timestamp, interval: dict
) -> int:
    """Persist product estimates and the category, control and specification tables."""
    metrics = {
        "categories": results.categories,
        "controls": results.controls,
        "specifications": quote_supplier_interval(results.specifications, interval),
        "supplier_bootstrap": interval,
        "diagnostics": results.diagnostics,
        "reliability": results.products["reliability"].value_counts().to_dict(),
    }
    with engine.begin() as connection:
        run_id = record_model_run(
            connection, "elasticity", "Hierarchical IV Poisson", through, metrics
        )
        products = results.products.drop(columns="category_id").assign(model_run_id=run_id)
        upsert(connection, "elasticity_estimates", products)
    return run_id


def _forecast_rows(future: pd.DataFrame, holdout: pd.DataFrame | None = None) -> pd.DataFrame:
    columns = ["product_id", "region_id", "week_start", "forecast_units"]
    if holdout is None:
        return future[columns]
    tested = holdout.rename(columns={"prediction": "forecast_units", "units": "actual_units"})
    rows = pd.concat(
        [tested[[*columns, "actual_units", "is_stockout"]], future[columns]], ignore_index=True
    )
    rows["actual_units"] = rows["actual_units"].astype("Int64")
    return rows


def store_forecasts(
    engine: Engine, results: ForecastResults, future: pd.DataFrame, artifact: Path
) -> int:
    """Persist hold-out predictions, live forecasts and the model comparison."""
    metrics = {
        "comparison": results.comparison,
        "folds": results.folds,
        "importance": results.importance.head(15),
        "relative_error": results.relative_error,
    }
    with engine.begin() as connection:
        run_id = record_model_run(
            connection,
            "forecast",
            results.model_name,
            results.trained_through,
            metrics,
            artifact_path=artifact,
        )
        rows = _forecast_rows(future, results.test_predictions).assign(model_run_id=run_id)
        upsert(connection, "demand_forecasts", rows)
    return run_id


def train_models(
    engine: Engine, models_dir: Path, bootstrap_draws: int = DRAWS, workers: int = 1
) -> dict[str, int]:
    """Full training run: elasticities, model comparison, live forecasts."""
    panel = load_panel(engine)
    through = panel["week_start"].max()
    interval = supplier_bootstrap(panel, bootstrap_draws, workers)
    estimates = estimate_elasticities(panel, shared_std_error=interval["std_error"])
    elasticity_run = store_elasticities(engine, estimates, through, interval)
    forecast = train_and_select(panel)
    path = save_model(forecast, models_dir)
    future = forecast_next_weeks(forecast.model, panel)
    forecast_run = store_forecasts(engine, forecast, future, path)
    logger.info("training complete", extra={"selected": forecast.model_name})
    return {"elasticity_run_id": elasticity_run, "forecast_run_id": forecast_run}


def refresh_forecasts(engine: Engine, models_dir: Path) -> dict[str, object]:
    """Re-score the next four weeks with the saved model, and check that it still fits."""
    panel = load_panel(engine)
    model = load_model(models_dir)
    future = forecast_next_weeks(model, panel)
    with engine.begin() as connection:
        run_id, metrics = connection.exec_driver_sql(
            "SELECT model_run_id, metrics FROM model_runs WHERE model_type = 'forecast' "
            "ORDER BY model_run_id DESC LIMIT 1"
        ).one()
        rows = upsert(
            connection, "demand_forecasts", _forecast_rows(future).assign(model_run_id=run_id)
        )
    chosen = next(m for m in metrics["comparison"] if m["selected"])
    health = recent_accuracy(model, panel, chosen["test_wape_4w"])
    if health["retrain"]:
        logger.warning("forecast needs retraining", extra={"reasons": health["reasons"]})
    return {"forecast_run_id": run_id, "rows": rows, "health": health}
