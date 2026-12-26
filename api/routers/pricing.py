"""Forecasts, recommendations, approvals and scenarios."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Body, HTTPException, Path, Query, Response

from api.dependencies import EngineDep, PageDep, StoreDep
from api.routers.catalog import CategoryQuery, by_category
from api.schemas import (
    Action,
    Approval,
    BatchSummary,
    BulkDecision,
    DatabaseId,
    Decision,
    DecisionResult,
    Forecast,
    Page,
    Recommendation,
    Status,
)
from pricepilot.optimization import PricingPolicy
from pricepilot.reporting.workbook import approved_price_list
from pricepilot.services.recommendations import decide, decide_many, generate_recommendations
from pricepilot.services.scenarios import ScenarioRequest, ScenarioResult, simulate_scenario
from pricepilot.services.store import data_origin, load_optimizer_inputs

router = APIRouter()

RecommendationId = Annotated[DatabaseId, Path()]


@router.get("/forecasts", tags=["pricing"])
def list_forecasts(
    store: StoreDep,
    page: PageDep,
    product_id: Annotated[int | None, Query(ge=1)] = None,
    region_id: Annotated[int | None, Query(ge=1)] = None,
) -> Page[Forecast]:
    """Weekly demand forecasts by product and region at current prices."""
    frame = store.load("forecast_next")
    if product_id is not None:
        frame = frame[frame["product_id"] == product_id]
    if region_id is not None:
        frame = frame[frame["region_id"] == region_id]
    return Page[Forecast].model_validate(page.apply(frame))


@router.get("/recommendations", tags=["pricing"])
def list_recommendations(
    store: StoreDep,
    page: PageDep,
    category: CategoryQuery = None,
    action: Action | None = None,
    status: Status | None = None,
    risk: Literal["high", "medium", "low"] | None = None,
    min_profit_impact: float | None = None,
) -> Page[Recommendation]:
    """The latest batch, largest projected contribution gain first."""
    frame = by_category(store.load("recommendations"), category)
    for column, wanted in (("action", action), ("status", status), ("risk", risk)):
        if wanted is not None:
            frame = frame[frame[column] == wanted]
    if min_profit_impact is not None:
        frame = frame[frame["profit_impact"] >= min_profit_impact]
    return Page[Recommendation].model_validate(page.apply(frame))


@router.post("/recommendations/generate", tags=["pricing"], responses={401: {}, 403: {}})
def generate(
    engine: EngineDep, policy: Annotated[PricingPolicy | None, Body()] = None
) -> BatchSummary:
    """Optimize every product under a policy. Repeating an identical request is a no-op."""
    try:
        return BatchSummary.model_validate(generate_recommendations(engine, policy, actor="api"))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post(
    "/recommendations/{recommendation_id}/approve",
    tags=["pricing"],
    responses={401: {}, 403: {}, 404: {}, 409: {}},
)
def approve(
    engine: EngineDep, recommendation_id: RecommendationId, body: Approval
) -> DecisionResult:
    """Record an approval. Nothing is sent to any pricing or commerce system."""
    result = decide(
        engine,
        recommendation_id,
        True,
        body.actor,
        body.note,
        body.approved_price,
        body.effective_date,
    )
    return DecisionResult.model_validate(result)


@router.post(
    "/recommendations/{recommendation_id}/reject",
    tags=["pricing"],
    responses={401: {}, 403: {}, 404: {}, 409: {}},
)
def reject(
    engine: EngineDep, recommendation_id: RecommendationId, body: Decision
) -> DecisionResult:
    """Record a rejection."""
    result = decide(engine, recommendation_id, False, body.actor, body.note)
    return DecisionResult.model_validate(result)


@router.post(
    "/recommendations/decisions",
    tags=["pricing"],
    responses={401: {}, 403: {}, 404: {}, 409: {}},
)
def decide_together(engine: EngineDep, body: BulkDecision) -> list[DecisionResult]:
    """Record one decision for several items. If one is not allowed, none is recorded."""
    results = decide_many(
        engine,
        body.recommendation_ids,
        body.approve,
        body.actor,
        body.note,
        body.effective_date,
    )
    return [DecisionResult.model_validate(result) for result in results]


@router.get("/recommendations/approved", tags=["pricing"])
def approved_prices(store: StoreDep) -> Response:
    """Approved prices as a CSV file, ready to load into another system by hand."""
    content = approved_price_list(store).to_csv(index=False)
    headers = {"Content-Disposition": 'attachment; filename="approved_prices.csv"'}
    return Response(content, media_type="text/csv", headers=headers)


@router.post("/scenarios/simulate", tags=["pricing"], responses={404: {}, 409: {}})
def simulate(store: StoreDep, request: ScenarioRequest) -> ScenarioResult:
    """Project four weeks under shocks. Changes nothing, so no key is needed."""
    try:
        return simulate_scenario(load_optimizer_inputs(store), request, data_origin(store))
    except LookupError as exc:
        raise HTTPException(404, "No products match the scenario filters") from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
