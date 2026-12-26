"""SQLAlchemy table definitions. Alembic migrations are generated from this metadata."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Money = Numeric(12, 2)
Rate = Numeric(6, 4)

RECOMMENDATION_ACTIONS = ("increase", "decrease", "maintain", "manual_review")
RECOMMENDATION_STATUSES = ("pending", "approved", "rejected", "superseded", "no_action")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


# --------------------------------------------------------------------------- reference data


class Category(Base):
    __tablename__ = "categories"
    category_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    category_code: Mapped[str] = mapped_column(String(8), unique=True)
    category_name: Mapped[str] = mapped_column(String(80), unique=True)


class Region(Base):
    __tablename__ = "regions"
    region_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    region_name: Mapped[str] = mapped_column(String(30), unique=True)


class Supplier(Base):
    __tablename__ = "suppliers"
    supplier_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    supplier_name: Mapped[str] = mapped_column(String(80), unique=True)
    country: Mapped[str] = mapped_column(String(2))
    lead_time_weeks: Mapped[int] = mapped_column(Integer)
    __table_args__ = (CheckConstraint("lead_time_weeks > 0", name="lead_time_positive"),)


class Product(Base):
    __tablename__ = "products"
    product_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    sku: Mapped[str] = mapped_column(String(60), unique=True)
    product_name: Mapped[str] = mapped_column(String(120))
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.category_id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.supplier_id"), index=True)
    brand_tier: Mapped[str] = mapped_column(String(20))
    variable_cost: Mapped[Decimal] = mapped_column(
        Money, comment="Freight, picking and packing per unit, on top of landed cost"
    )
    launch_date: Mapped[date] = mapped_column(Date)
    price_floor: Mapped[Decimal | None] = mapped_column(
        Money, comment="Lowest allowed list price, for example a minimum advertised price"
    )
    __table_args__ = (
        CheckConstraint("variable_cost >= 0", name="variable_cost_non_negative"),
        CheckConstraint("price_floor > 0", name="price_floor"),
    )


class Customer(Base):
    __tablename__ = "customers"
    customer_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    customer_name: Mapped[str] = mapped_column(String(80))
    segment: Mapped[str] = mapped_column(String(40))
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.region_id"), index=True)
    state: Mapped[str] = mapped_column(String(2))
    discount_tier: Mapped[str] = mapped_column(String(20))
    signup_date: Mapped[date] = mapped_column(Date)


class Competitor(Base):
    __tablename__ = "competitors"
    competitor_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    competitor_name: Mapped[str] = mapped_column(String(60), unique=True)
    competitor_type: Mapped[str] = mapped_column(String(40))


class Promotion(Base):
    __tablename__ = "promotions"
    promotion_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    promotion_name: Mapped[str] = mapped_column(String(80))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    __table_args__ = (CheckConstraint("end_date >= start_date", name="dates_ordered"),)


class PromotionProduct(Base):
    __tablename__ = "promotion_products"
    promotion_id: Mapped[int] = mapped_column(
        ForeignKey("promotions.promotion_id"), primary_key=True
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.product_id"), primary_key=True, index=True
    )
    discount_pct: Mapped[Decimal] = mapped_column(Rate)
    __table_args__ = (CheckConstraint("discount_pct > 0 AND discount_pct < 1", name="discount"),)


# --------------------------------------------------------------------------- facts


class ProductPrice(Base):
    __tablename__ = "product_prices"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), primary_key=True)
    week_start: Mapped[date] = mapped_column(Date, primary_key=True, index=True)
    list_price: Mapped[Decimal] = mapped_column(Money)
    promo_discount_pct: Mapped[Decimal] = mapped_column(Rate, server_default="0")
    unit_cost: Mapped[Decimal] = mapped_column(Money)
    __table_args__ = (
        CheckConstraint("list_price > 0", name="price_positive"),
        CheckConstraint("unit_cost > 0", name="cost_positive"),
        CheckConstraint("promo_discount_pct >= 0 AND promo_discount_pct < 1", name="discount"),
        CheckConstraint("EXTRACT(ISODOW FROM week_start) = 1", name="week_starts_monday"),
    )


class CompetitorPrice(Base):
    __tablename__ = "competitor_prices"
    competitor_id: Mapped[int] = mapped_column(
        ForeignKey("competitors.competitor_id"), primary_key=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), primary_key=True)
    observed_date: Mapped[date] = mapped_column(Date, primary_key=True)
    price: Mapped[Decimal] = mapped_column(Money)
    __table_args__ = (
        CheckConstraint("price > 0", name="price_positive"),
        Index("ix_competitor_prices_product_date", "product_id", "observed_date"),
    )


class InventorySnapshot(Base):
    __tablename__ = "inventory_snapshots"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), primary_key=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.region_id"), primary_key=True)
    week_start: Mapped[date] = mapped_column(Date, primary_key=True, index=True)
    on_hand_start: Mapped[int] = mapped_column(
        Integer, comment="Available to sell this week, after receipts"
    )
    units_received: Mapped[int] = mapped_column(Integer)
    on_hand_end: Mapped[int] = mapped_column(Integer)
    on_order: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        CheckConstraint(
            "on_hand_start >= 0 AND on_hand_end >= 0 AND units_received >= 0 AND on_order >= 0",
            name="non_negative",
        ),
        CheckConstraint("on_hand_end <= on_hand_start", name="closing"),
    )


class Transaction(Base):
    __tablename__ = "transactions"
    transaction_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    transaction_date: Mapped[date] = mapped_column(Date, index=True)


class TransactionItem(Base):
    __tablename__ = "transaction_items"
    line_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.transaction_id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    list_price: Mapped[Decimal] = mapped_column(Money)
    promo_discount_pct: Mapped[Decimal] = mapped_column(Rate)
    customer_discount_pct: Mapped[Decimal] = mapped_column(Rate)
    unit_price: Mapped[Decimal] = mapped_column(Money, comment="Net price actually invoiced")
    unit_cost: Mapped[Decimal] = mapped_column(Money, comment="Landed cost at time of sale")
    __table_args__ = (
        UniqueConstraint("transaction_id", "product_id"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price > 0 AND unit_price <= list_price", name="net_below_list"),
        CheckConstraint("unit_cost > 0", name="cost_positive"),
        CheckConstraint(
            "promo_discount_pct >= 0 AND promo_discount_pct < 1 "
            "AND customer_discount_pct >= 0 AND customer_discount_pct < 1",
            name="discounts",
        ),
    )


class ReturnedGoods(Base):
    __tablename__ = "returns"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), primary_key=True)
    week_start: Mapped[date] = mapped_column(Date, primary_key=True)
    quantity: Mapped[int] = mapped_column(Integer)
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity_positive"),)


# --------------------------------------------------------------------------- business data


class BusinessSettings(Base):
    """One row: whose data this is and the cost rates that apply to every sale."""

    __tablename__ = "business_settings"
    settings_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    company_name: Mapped[str] = mapped_column(String(80))
    origin: Mapped[str] = mapped_column(String(10))
    currency: Mapped[str] = mapped_column(String(3))
    payment_fee_rate: Mapped[Decimal] = mapped_column(Rate)
    default_return_rate: Mapped[Decimal] = mapped_column(Rate)
    __table_args__ = (
        CheckConstraint("settings_id = 1", name="one_row"),
        CheckConstraint(_in("origin", ("synthetic", "business")), name="origin"),
        CheckConstraint(
            "payment_fee_rate >= 0 AND payment_fee_rate < 0.2 "
            "AND default_return_rate >= 0 AND default_return_rate < 0.5",
            name="rates",
        ),
    )


class DataImport(Base):
    """One accepted import of company files. The files stay on disk, so it can be restored."""

    __tablename__ = "data_imports"
    import_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    source_name: Mapped[str] = mapped_column(String(120))
    actor: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(12))
    quality_score: Mapped[int] = mapped_column(Integer)
    report: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    directory: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        CheckConstraint(_in("status", ("active", "superseded", "rolled_back")), name="status"),
    )


# --------------------------------------------------------------------------- analytics outputs


class ModelRun(Base):
    __tablename__ = "model_runs"
    model_run_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    model_type: Mapped[str] = mapped_column(String(20))
    model_name: Mapped[str] = mapped_column(String(60))
    trained_through: Mapped[date] = mapped_column(Date)
    is_selected: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    parameters: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    metrics: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    artifact_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        CheckConstraint(_in("model_type", ("forecast", "elasticity", "simulation")), name="type"),
        Index("ix_model_runs_type_created", "model_type", "created_at"),
    )


class ElasticityEstimate(Base):
    __tablename__ = "elasticity_estimates"
    model_run_id: Mapped[int] = mapped_column(
        ForeignKey("model_runs.model_run_id", ondelete="CASCADE"), primary_key=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), primary_key=True)
    raw_elasticity: Mapped[float | None] = mapped_column(Double)
    raw_std_error: Mapped[float | None] = mapped_column(Double)
    category_elasticity: Mapped[float] = mapped_column(Double)
    elasticity: Mapped[float] = mapped_column(Double, comment="Shrunk estimate used for pricing")
    std_error: Mapped[float] = mapped_column(Double)
    ci_low: Mapped[float] = mapped_column(Double)
    ci_high: Mapped[float] = mapped_column(Double)
    cross_elasticity: Mapped[float] = mapped_column(Double)
    weight_on_product: Mapped[float] = mapped_column(Double)
    price_variation: Mapped[float] = mapped_column(Double)
    observations: Mapped[int] = mapped_column(Integer)
    reliability: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(20))
    __table_args__ = (CheckConstraint(_in("reliability", ("high", "medium", "low")), name="rel"),)


class DemandForecast(Base):
    __tablename__ = "demand_forecasts"
    model_run_id: Mapped[int] = mapped_column(
        ForeignKey("model_runs.model_run_id", ondelete="CASCADE"), primary_key=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), primary_key=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.region_id"), primary_key=True)
    week_start: Mapped[date] = mapped_column(Date, primary_key=True)
    forecast_units: Mapped[float] = mapped_column(Double)
    actual_units: Mapped[int | None] = mapped_column(
        Integer, comment="Filled for the hold-out period only"
    )
    is_stockout: Mapped[bool | None] = mapped_column(Boolean)


class PricingRecommendation(Base):
    __tablename__ = "pricing_recommendations"
    recommendation_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    batch_key: Mapped[str] = mapped_column(
        String(64), comment="Identifies one generation request; makes regeneration idempotent"
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), index=True)
    as_of_date: Mapped[date] = mapped_column(Date)
    objective: Mapped[str] = mapped_column(String(20))
    current_price: Mapped[Decimal] = mapped_column(Money)
    recommended_price: Mapped[Decimal] = mapped_column(Money)
    price_change_pct: Mapped[float] = mapped_column(Double)
    unit_cost: Mapped[Decimal] = mapped_column(Money)
    variable_cost: Mapped[Decimal] = mapped_column(Money)
    price_realization: Mapped[float] = mapped_column(Double)
    current_margin_pct: Mapped[float] = mapped_column(Double)
    projected_margin_pct: Mapped[float] = mapped_column(Double)
    competitor_avg_price: Mapped[Decimal | None] = mapped_column(Money)
    elasticity: Mapped[float] = mapped_column(Double)
    elasticity_ci_low: Mapped[float] = mapped_column(Double)
    elasticity_ci_high: Mapped[float] = mapped_column(Double)
    current_demand: Mapped[float] = mapped_column(Double)
    projected_demand: Mapped[float] = mapped_column(Double)
    revenue_impact: Mapped[float] = mapped_column(Double)
    profit_impact: Mapped[float] = mapped_column(Double)
    profit_impact_low: Mapped[float] = mapped_column(Double)
    profit_impact_high: Mapped[float] = mapped_column(Double)
    probability_of_gain: Mapped[float] = mapped_column(Double)
    confidence: Mapped[str] = mapped_column(String(10))
    risk: Mapped[str] = mapped_column(String(10))
    action: Mapped[str] = mapped_column(String(15))
    rationale: Mapped[str] = mapped_column(Text)
    binding_constraints: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String(12))
    basis: Mapped[str] = mapped_column(String(20), server_default="optimized")
    current_revenue: Mapped[float] = mapped_column(Double, server_default="0")
    current_profit: Mapped[float] = mapped_column(Double, server_default="0")
    breakeven_elasticity: Mapped[float | None] = mapped_column(Double)
    failure_conditions: Mapped[str] = mapped_column(Text, server_default="")
    approved_price: Mapped[Decimal | None] = mapped_column(
        Money, comment="Set by the reviewer; may differ from the recommended price"
    )
    effective_date: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    activated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="When the batch last became the current one",
    )
    __table_args__ = (
        UniqueConstraint("batch_key", "product_id"),
        CheckConstraint(
            "confidence IN ('high', 'medium', 'low') AND risk IN ('high', 'medium', 'low') "
            "AND probability_of_gain BETWEEN 0 AND 1",
            name="labels",
        ),
        CheckConstraint(
            "approved_price > 0 AND (status = 'approved' OR approved_price IS NULL)",
            name="approval",
        ),
        CheckConstraint(_in("action", RECOMMENDATION_ACTIONS), name="action"),
        CheckConstraint(_in("status", RECOMMENDATION_STATUSES), name="status"),
        CheckConstraint("recommended_price > 0 AND current_price > 0", name="prices_positive"),
        Index("ix_pricing_recommendations_status", "status", "profit_impact"),
    )


class RecommendationHistory(Base):
    """Append-only audit trail (updates and deletes are blocked by a trigger)."""

    __tablename__ = "recommendation_history"
    history_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    recommendation_id: Mapped[int] = mapped_column(
        ForeignKey("pricing_recommendations.recommendation_id"), index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(12))
    to_status: Mapped[str] = mapped_column(String(12))
    actor: Mapped[str] = mapped_column(String(80))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StrategyResult(Base):
    __tablename__ = "strategy_results"
    model_run_id: Mapped[int] = mapped_column(
        ForeignKey("model_runs.model_run_id", ondelete="CASCADE"), primary_key=True
    )
    scenario: Mapped[str] = mapped_column(String(40), primary_key=True)
    strategy: Mapped[str] = mapped_column(String(40), primary_key=True)
    seed: Mapped[int] = mapped_column(Integer, primary_key=True)
    revenue: Mapped[float] = mapped_column(Double)
    contribution: Mapped[float] = mapped_column(Double)
    gross_profit: Mapped[float] = mapped_column(Double)
    units: Mapped[float] = mapped_column(Double)
    stockout_rate: Mapped[float] = mapped_column(Double)
    inventory_utilization: Mapped[float] = mapped_column(Double)


class CompetitorAlert(Base):
    __tablename__ = "competitor_alerts"
    alert_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.product_id"), index=True)
    competitor_id: Mapped[int] = mapped_column(ForeignKey("competitors.competitor_id"))
    observed_date: Mapped[date] = mapped_column(Date)
    previous_price: Mapped[Decimal] = mapped_column(Money)
    new_price: Mapped[Decimal] = mapped_column(Money)
    change_pct: Mapped[float] = mapped_column(Double)
    estimated_weekly_revenue_impact: Mapped[float] = mapped_column(Double)
    severity: Mapped[str] = mapped_column(String(10))
    needs_review: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("product_id", "competitor_id", "observed_date"),
        CheckConstraint(_in("severity", ("high", "medium", "low")), name="severity"),
    )


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    workflow_run_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    workflow_name: Mapped[str] = mapped_column(String(60))
    execution_key: Mapped[str] = mapped_column(String(120), unique=True)
    status: Mapped[str] = mapped_column(String(10))
    details: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(_in("status", ("running", "success", "failed")), name="status"),
        Index("ix_workflow_runs_name_started", "workflow_name", "started_at"),
    )


class DataQualityIssue(Base):
    __tablename__ = "data_quality_issues"
    issue_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    table_name: Mapped[str] = mapped_column(String(60))
    rule: Mapped[str] = mapped_column(String(60))
    record_key: Mapped[str] = mapped_column(String(120))
    observed_value: Mapped[str] = mapped_column(Text)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    __table_args__ = (UniqueConstraint("table_name", "rule", "record_key"),)


class AIUsage(Base):
    __tablename__ = "ai_usage"
    usage_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    model: Mapped[str] = mapped_column(String(60))
    prompt_version: Mapped[str] = mapped_column(String(20))
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Double)
    outcome: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
