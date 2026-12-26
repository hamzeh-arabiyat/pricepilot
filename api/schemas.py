"""Request and response models. Extra dataset columns never leak: only declared fields are sent."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Action = Literal["increase", "decrease", "maintain", "manual_review"]
Status = Literal["pending", "approved", "rejected", "superseded", "no_action"]


class Page[T](BaseModel):
    """A page of results."""

    total: int
    limit: int
    offset: int
    items: list[T]


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    data_source: Literal["postgres", "snapshot"]
    data: Literal["synthetic"] = "synthetic"
    last_data_week: date | None
    models_trained: bool
    ai_mode: Literal["live", "offline"]


class Product(BaseModel):
    product_id: int
    sku: str
    product_name: str
    category_name: str
    brand_tier: str
    list_price: float
    unit_cost: float
    competitor_avg_price: float | None
    price_index: float | None
    units_13w: float | None
    revenue_13w: float | None
    contribution_13w: float | None
    on_hand: int
    weeks_of_supply: float | None


class ProductWeek(BaseModel):
    week_start: date
    units: int
    revenue: float
    list_price: float
    competitor_avg_price: float | None


class Elasticity(BaseModel):
    product_id: int
    sku: str
    product_name: str
    category_name: str
    elasticity: float
    std_error: float
    ci_low: float
    ci_high: float
    raw_elasticity: float | None
    category_elasticity: float
    cross_elasticity: float
    reliability: Literal["high", "medium", "low"]
    source: str


class Recommendation(BaseModel):
    recommendation_id: int
    product_id: int
    sku: str
    product_name: str
    category_name: str
    as_of_date: date
    objective: str
    action: Action
    status: Status
    current_price: float
    recommended_price: float
    price_change_pct: float
    unit_cost: float
    current_margin_pct: float
    projected_margin_pct: float
    competitor_avg_price: float | None
    elasticity: float
    elasticity_ci_low: float
    elasticity_ci_high: float
    current_demand: float
    projected_demand: float
    revenue_impact: float
    profit_impact: float
    profit_impact_low: float
    profit_impact_high: float
    probability_of_gain: float
    confidence: Literal["high", "medium", "low"]
    risk: Literal["high", "medium", "low"]
    rationale: str
    binding_constraints: list[str]


class ProductDetail(BaseModel):
    product: Product
    elasticity: Elasticity | None
    recommendation: Recommendation | None
    recent_weeks: list[ProductWeek]


class MetricValue(BaseModel):
    value: float
    vs_prior_quarter: float | None
    vs_prior_year: float | None
    comparison_unit: Literal["percent", "points"]


class Overview(BaseModel):
    period_end: date
    weeks: int
    metrics: dict[str, MetricValue]
    recommendations: dict[str, float]


class CompetitorIndex(BaseModel):
    category_name: str
    competitor_name: str
    products_compared: int
    price_index: float


class CompetitorMove(BaseModel):
    sku: str
    product_name: str
    category_name: str
    competitor_name: str
    observed_date: date
    previous_price: float
    new_price: float
    change_pct: float
    our_price: float


class CompetitorAnalytics(BaseModel):
    price_index: list[CompetitorIndex]
    recent_moves: list[CompetitorMove]


class Forecast(BaseModel):
    product_id: int
    region_id: int
    week_start: date
    forecast_units: float


class BatchSummary(BaseModel):
    batch_key: str
    created: bool = Field(description="False when an identical request had already been stored")
    counts: dict[str, int]
    projected_profit_impact: float


class Decision(BaseModel):
    """Who decided and why. The actor and note are kept in the audit trail."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    actor: str = Field(min_length=2, max_length=60, examples=["pricing.manager"])
    note: str | None = Field(None, max_length=500)


class DecisionResult(BaseModel):
    recommendation_id: int
    status: Status
    actor: str
    note: str | None


class WorkflowLog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_name: str = Field(min_length=1, max_length=60)
    execution_key: str = Field(min_length=1, max_length=120)
    status: Literal["running", "success", "failed"]
    details: dict = Field(default_factory=dict)
