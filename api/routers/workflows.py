"""Endpoints called by the n8n workflows. All need the API key and are safe to retry."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from api.dependencies import EngineDep, PageDep, SettingsDep, StoreDep
from api.schemas import WorkflowLog
from pricepilot.services.monitoring import (
    check_data_quality,
    detect_competitor_alerts,
    log_workflow_run,
    refresh_competitor_prices,
)
from pricepilot.services.training import refresh_forecasts

router = APIRouter(prefix="/workflows", tags=["workflows"], responses={401: {}, 403: {}})


@router.post("/competitor-refresh")
def competitor_refresh(engine: EngineDep, settings: SettingsDep) -> dict:
    """Validate and load the next synthetic competitor feed."""
    return refresh_competitor_prices(engine, settings.seed)


@router.post("/data-quality")
def data_quality(engine: EngineDep) -> dict:
    """Run the blocking checks. ``passed`` false means pricing should not continue."""
    return check_data_quality(engine)


@router.post("/forecast-refresh")
def forecast_refresh(engine: EngineDep, settings: SettingsDep) -> dict:
    """Re-score the next four weeks with the saved model. ``health.retrain`` flags drift."""
    try:
        return refresh_forecasts(engine, settings.models_dir)
    except FileNotFoundError as exc:
        raise HTTPException(409, "No trained model found. Run `pricepilot train` first.") from exc


@router.post("/competitor-alerts")
def competitor_alerts(engine: EngineDep) -> dict:
    """Store alerts for large competitor moves and return the totals."""
    return detect_competitor_alerts(engine)


@router.get("/competitor-alerts")
def list_competitor_alerts(store: StoreDep, page: PageDep, needs_review: bool = True) -> dict:
    """Stored alerts, newest and largest first."""
    alerts = store.load("competitor_alerts")
    return page.apply(alerts[alerts["needs_review"]] if needs_review else alerts)


@router.post("/log")
def log(engine: EngineDep, body: WorkflowLog) -> JSONResponse:
    """Create or update one execution record, keyed by ``execution_key``."""
    run_id = log_workflow_run(
        engine, body.workflow_name, body.execution_key, body.status, body.details
    )
    return JSONResponse({"workflow_run_id": run_id, "status": body.status})
