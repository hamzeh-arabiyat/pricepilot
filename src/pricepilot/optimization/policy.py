"""Management-configurable pricing policy."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Objective(StrEnum):
    """What the optimizer maximizes."""

    PROFIT = "profit"
    REVENUE = "revenue"
    VOLUME = "volume"
    REDUCE_INVENTORY = "reduce_inventory"
    COMPETITIVE = "competitive"


class PricingPolicy(BaseModel):
    """Objective, guardrails and evidence thresholds. Fractions, not percentages (0.10 = 10%)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    objective: Objective = Objective.PROFIT
    horizon_weeks: int = Field(4, ge=1, le=13)

    # Guardrails for each product
    min_contribution_margin: float = Field(0.08, ge=0, lt=0.9)
    max_increase: float = Field(0.10, ge=0, le=0.5)
    max_decrease: float = Field(0.10, ge=0, le=0.5)
    max_premium_to_competitors: float | None = Field(0.20, ge=0)
    max_discount_to_competitors: float | None = Field(0.25, ge=0, lt=1)
    price_support_margin: float = Field(
        0.05, ge=0, description="How far outside the past year's price range we may go"
    )
    round_to_price_points: bool = True

    # Evidence thresholds
    min_probability_of_gain: float = Field(0.70, ge=0.5, le=1)
    min_probability_for_cuts: float = Field(
        0.85,
        ge=0.5,
        le=1,
        description="Cuts need stronger evidence: they are chosen where price sensitivity looks "
        "highest, which is also where it is most often overestimated",
    )
    min_gain_pct: float = Field(0.005, ge=0, description="Ignore gains below this profit share")
    min_gain_dollars: float = Field(
        10.0, ge=0, description="Ignore gains below this amount per product and horizon"
    )
    repricing_cost: float = Field(
        5.0, ge=0, description="Cost of changing one price: labels, systems and checking"
    )
    pass_through_trigger: float | None = Field(
        0.03,
        ge=0,
        description="Pass on supplier increases above this share where the demand evidence "
        "supports no other price; None keeps the old price instead",
    )
    risk_aversion: float = Field(
        0.25, ge=0, le=10, description="Standard deviations deducted from gain"
    )
    profit_tolerance: float = Field(
        0.05, ge=0, le=0.5, description="Profit a non-profit objective may give up"
    )

    # Portfolio limits, solved jointly when they bind
    max_price_changes: int | None = Field(None, ge=0)
    min_portfolio_volume: float | None = Field(
        0.97,
        gt=0,
        le=1.5,
        description="Floor on total volume, valued at today's prices, as a share of the volume "
        "expected at each product's usual margin and today's cost. Profit alone would trade "
        "away far more volume than most distributors accept; None removes the floor.",
    )
