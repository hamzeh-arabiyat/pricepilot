"""Health, products and analytics (read-only)."""

from __future__ import annotations

from typing import Annotated, Literal

import pandas as pd
from fastapi import APIRouter, HTTPException, Path, Query
from sqlalchemy.exc import SQLAlchemyError

from api.dependencies import AssistantDep, PageDep, StoreDep
from api.schemas import (
    CompetitorAnalytics,
    DatabaseId,
    Elasticity,
    Health,
    Overview,
    Page,
    Product,
    ProductDetail,
)
from pricepilot import __version__
from pricepilot.analytics.metrics import overview, recommendation_totals
from pricepilot.services.store import data_origin, latest_run
from pricepilot.services.training import json_safe

router = APIRouter()

CategoryQuery = Annotated[str | None, Query(description="Exact category name", max_length=60)]


def by_category(frame: pd.DataFrame, category: str | None) -> pd.DataFrame:
    """Keep one category, or everything when no filter is given."""
    return frame if category is None else frame[frame["category_name"] == category]


@router.get("/health", tags=["system"])
def health(store: StoreDep, assistant: AssistantDep) -> Health:
    """Report readiness. ``degraded`` means the data or models are not in place yet."""
    last_week, trained, origin = None, False, None
    try:
        origin = data_origin(store)
        last_week = store.load("business_date")["last_week"].iloc[0]
        trained = latest_run(store, "forecast") is not None
    except (SQLAlchemyError, IndexError):
        pass  # an empty or unreachable database is what this endpoint is here to report
    return Health(
        status="ok" if last_week and trained else "degraded",
        version=__version__,
        data_source="snapshot" if store.read_only else "postgres",
        data=origin,
        last_data_week=last_week,
        models_trained=trained,
        ai_mode=assistant.mode,
    )


@router.get("/products", tags=["products"])
def list_products(
    store: StoreDep,
    page: PageDep,
    category: CategoryQuery = None,
    search: Annotated[str | None, Query(max_length=60, description="SKU or name contains")] = None,
    sort: Literal[
        "product_id", "revenue_13w", "contribution_13w", "list_price_index"
    ] = "product_id",
) -> Page[Product]:
    """Products with current price, cost, competitor position and recent sales."""
    frame = by_category(store.load("product_snapshot"), category)
    if search:
        text = frame["sku"] + " " + frame["product_name"]
        frame = frame[text.str.contains(search, case=False, regex=False)]
    frame = frame.sort_values(sort, ascending=sort == "product_id", na_position="last")
    return Page[Product].model_validate(page.apply(frame))


@router.get("/products/{product_id}", tags=["products"], responses={404: {}})
def get_product(store: StoreDep, product_id: Annotated[DatabaseId, Path()]) -> ProductDetail:
    """One product with its elasticity, latest recommendation and last 26 weeks."""

    def rows(name: str) -> list[dict]:
        return json_safe(store.load(name, product_id))

    product = rows("product_snapshot")
    if not product:
        raise HTTPException(404, f"Product {product_id} not found")
    elasticity, recommendation = rows("elasticities"), rows("recommendations")
    return ProductDetail.model_validate(
        {
            "product": product[0],
            "elasticity": elasticity[0] if elasticity else None,
            "recommendation": recommendation[0] if recommendation else None,
            "recent_weeks": rows("product_week")[-26:],
        }
    )


@router.get("/analytics/overview", tags=["analytics"])
def analytics_overview(store: StoreDep) -> Overview:
    """Headline KPIs for the last 13 weeks, with recommendation totals."""
    totals = recommendation_totals(store.load("recommendations"))
    return Overview.model_validate({**overview(store), "recommendations": totals})


@router.get("/analytics/competitors", tags=["analytics"])
def analytics_competitors(store: StoreDep, category: CategoryQuery = None) -> CompetitorAnalytics:
    """Price index by category and competitor, plus the latest large price moves."""
    index = by_category(store.load("competitor_price_index"), category)
    moves = by_category(store.load("competitor_price_moves"), category)
    return CompetitorAnalytics.model_validate(
        {"price_index": json_safe(index), "recent_moves": json_safe(moves)}
    )


@router.get("/analytics/elasticity", tags=["analytics"])
def analytics_elasticity(
    store: StoreDep,
    page: PageDep,
    category: CategoryQuery = None,
    reliability: Literal["high", "medium", "low"] | None = None,
) -> Page[Elasticity]:
    """Estimated price elasticities with confidence intervals and reliability."""
    frame = by_category(store.load("elasticities"), category)
    if reliability:
        frame = frame[frame["reliability"] == reliability]
    return Page[Elasticity].model_validate(page.apply(frame))
