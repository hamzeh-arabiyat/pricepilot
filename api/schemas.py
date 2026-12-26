"""Request and response models. Extra dataset columns never leak: only declared fields are sent."""

from __future__ import annotations

import json
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue, field_validator

Action = Literal["increase", "decrease", "maintain", "manual_review"]
DatabaseId = Annotated[int, Field(ge=1, le=2_147_483_647)]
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
    data: Literal["synthetic", "business"] | None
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
    list_price_index: float | None
    net_price_index: float | None
    units_13w: float | None
    revenue_13w: float | None
    contribution_13w: float | None
    on_hand: int | None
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
    basis: str
    failure_conditions: str
    breakeven_elasticity: float | None
    current_revenue: float
    current_profit: float
    approved_price: float | None
    effective_date: date | None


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
    net_price_index: float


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


def _no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain NUL characters")
    return value


Text = Annotated[str, AfterValidator(_no_nul)]


class Decision(BaseModel):
    """Who decided and why. The actor and note are kept in the audit trail."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    actor: Text = Field(min_length=2, max_length=60, examples=["pricing.manager"])
    note: Text | None = Field(None, max_length=500)


class Approval(Decision):
    """An approval, optionally at another price or from a later date."""

    approved_price: float | None = Field(None, gt=0, le=1e7, allow_inf_nan=False)
    effective_date: date | None = None


class BulkDecision(Decision):
    """The same decision for several items. Manual-review items need their own approval."""

    recommendation_ids: list[DatabaseId] = Field(min_length=1, max_length=5000)
    approve: bool
    effective_date: date | None = None


class DecisionResult(BaseModel):
    recommendation_id: int
    status: Status
    actor: str
    note: str | None
    approved_price: float | None
    effective_date: date | None


class WorkflowLog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_name: Text = Field(min_length=1, max_length=60)
    execution_key: Text = Field(min_length=1, max_length=120)
    status: Literal["running", "success", "failed"]
    details: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("details")
    @classmethod
    def small_and_storable(cls, value: dict) -> dict:
        """PostgreSQL JSON has no NaN and no NUL, and a log entry needs no megabytes."""
        try:
            stored = json.dumps(value, allow_nan=False)
        except ValueError as exc:
            raise ValueError("details must not contain NaN or infinity") from exc
        if len(stored) > 20_000 or "\\u0000" in stored:
            raise ValueError("details must be under 20,000 characters and without NUL")
        return value
