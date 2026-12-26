"""The only functions the assistant may call. All are read-only and take validated arguments.

There is no SQL tool: the model picks a function and typed parameters, never a query. The
offline mode calls the same functions, so both modes answer from identical figures.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from pricepilot.analytics.metrics import (
    EVIDENCE_NOTE,
    overview,
    recommendation_totals,
    strategy_losses,
)
from pricepilot.services.scenarios import ScenarioRequest, simulate_scenario
from pricepilot.services.store import (
    Store,
    data_origin,
    latest_run,
    load_optimizer_inputs,
    require_run,
)
from pricepilot.services.training import json_safe

MAX_TEXT = 700
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]+")


class ToolInput(BaseModel):
    """Base for tool arguments. Unknown arguments are rejected."""

    model_config = ConfigDict(extra="forbid")


class NoInput(ToolInput):
    pass


class RecommendationFilter(ToolInput):
    category: str | None = Field(None, description="Exact category name, or null for all")
    action: Literal["increase", "decrease", "maintain", "manual_review"] | None = Field(
        None, description="Recommended action, or null for all"
    )
    decision: Literal["pending", "approved", "rejected"] | None = Field(
        None, description="Decision so far, or null for all"
    )
    limit: int = Field(8, ge=1, le=20, description="Products to list, largest impact first")


class ProductSearch(ToolInput):
    """Every condition given must hold. High and low mean the top and bottom quarter."""

    category: str | None = Field(None, description="Exact category name, or null for all")
    volume: Literal["high", "low"] | None = Field(None, description="Units sold in 13 weeks")
    margin: Literal["high", "low"] | None = Field(None, description="Gross margin in 13 weeks")
    margin_trend: Literal["falling"] | None = Field(
        None, description="Unit cost rose over six months and the price did not follow"
    )
    stock: Literal["at_risk", "excess"] | None = Field(None, description="Stock position")
    price_position: Literal["above", "below"] | None = Field(
        None, description="List price at least 5% above or below the average competitor"
    )
    sensitivity: Literal["high", "low"] | None = Field(
        None, description="Estimated price sensitivity, products with weak evidence left out"
    )
    limit: int = Field(8, ge=1, le=20, description="Products to list, largest revenue first")


class ProductComparison(ToolInput):
    skus: list[str] = Field(min_length=2, max_length=5, description="SKUs to compare")


class MarginFilter(ToolInput):
    category: str | None = Field(None, description="Exact category name, or null for all")
    order: Literal["lowest", "highest"] = Field("lowest", description="Which end to list")
    limit: int = Field(8, ge=1, le=20, description="Products to list")


class ProductLookup(ToolInput):
    sku: str = Field(max_length=20, description="Stock keeping unit, for example BRK-0012")


class MoveFilter(ToolInput):
    category: str | None = Field(None, description="Exact category name, or null for all")
    limit: int = Field(8, ge=1, le=20, description="Alerts to list, largest impact first")


class ScenarioInput(ToolInput):
    """Shocks are fractions: 0.10 means +10 percent. Use 0 for no change."""

    price_change: float = Field(0.0, ge=-0.5, le=0.5)
    cost_change: float = Field(0.0, ge=-0.5, le=1.0)
    competitor_change: float = Field(0.0, ge=-0.5, le=0.5)
    demand_change: float = Field(0.0, ge=-0.9, le=2.0)
    category: str | None = Field(None, description="Exact category name, or null for all")
    sku: str | None = Field(None, max_length=20, description="One product, or null for all")


def clean_text(value: str) -> str:
    """Neutralise free text that came from outside: no control or invisible characters, bounded."""
    return _CONTROL.sub(" ", value).replace("<", "(").replace(">", ")")[:MAX_TEXT]


def _rounded(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 2) if abs(value) >= 10 else round(value, 6)
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    return value


def _rows(frame: pd.DataFrame, columns: list[str], limit: int = 20) -> list[dict]:
    return json_safe(frame.head(limit)[columns])


def _in_category(frame: pd.DataFrame, category: str | None) -> pd.DataFrame:
    if category is None:
        return frame
    chosen = frame[frame["category_name"].str.lower() == category.lower()]
    if chosen.empty:
        known = sorted(frame["category_name"].unique())
        raise LookupError(f"no rows for category {category!r}; available here: {known}")
    return chosen


def business_overview(store: Store, _: NoInput) -> dict:
    """KPIs for the last 13 weeks against the prior quarter and prior year."""
    return overview(store)


def category_performance(store: Store, _: NoInput) -> dict:
    return {"weeks": 13, "categories": json_safe(store.load("category_profitability"))}


def margin_drivers(store: Store, _: NoInput) -> dict:
    """What moved gross margin in the latest four weeks, and revenue against last year."""
    bridge = store.load("margin_bridge")
    effects = ["price_effect_pp", "cost_effect_pp", "mix_effect_pp"]
    bridge["total_effect_pp"] = bridge[effects].sum(axis=1)
    return {
        "margin_comparison": "latest 4 weeks against the 4 weeks before",
        "gross_margin_previous": float(bridge["total_margin_prior_pct"].iloc[0]),
        "gross_margin_current": float(bridge["total_margin_current_pct"].iloc[0]),
        "margin_change_pp": float(bridge["total_effect_pp"].sum()),
        "totals_pp": json_safe(bridge[effects].sum().to_dict()),
        "by_category": _rows(
            bridge.sort_values("total_effect_pp"), ["category_name", *effects, "total_effect_pp"]
        ),
        "revenue_comparison": "latest 13 weeks against the same weeks last year",
        "revenue_drivers": json_safe(
            store.load("price_volume_mix").drop(columns="category_name").sum().to_dict()
        ),
    }


def product_margins(store: Store, args: MarginFilter) -> dict:
    """Products that earned the lowest or highest gross margin over the last 13 weeks."""
    sold = _in_category(store.load("product_snapshot"), args.category)
    sold = sold[sold["revenue_13w"] > 0]
    sold = sold.assign(gross_margin_pct=sold["gross_profit_13w"] / sold["revenue_13w"])
    columns = ["sku", "product_name", "category_name", "list_price", "unit_cost",
               "revenue_13w", "gross_margin_pct"]  # fmt: skip
    ranked = sold.sort_values("gross_margin_pct", ascending=args.order == "lowest")
    return {
        "weeks": 13,
        "order": args.order,
        "products_sold": len(sold),
        "products": _rows(ranked, columns, args.limit),
    }


def price_recommendations(store: Store, args: RecommendationFilter) -> dict:
    """Totals plus the products with the largest projected contribution gain."""
    frame = _in_category(store.load("recommendations"), args.category)
    totals = recommendation_totals(frame)
    if args.action:
        frame = frame[frame["action"] == args.action]
    if args.decision:
        frame = frame[frame["status"] == args.decision]
    columns = [
        "sku",
        "product_name",
        "category_name",
        "action",
        "status",
        "current_price",
        "recommended_price",
        "price_change_pct",
        "profit_impact",
        "profit_impact_low",
        "profit_impact_high",
        "probability_of_gain",
        "confidence",
        "risk",
    ]
    ranked = frame.sort_values("profit_impact", ascending=False)
    return {
        "horizon_weeks": 4,
        "totals": totals,
        "matching": len(ranked),
        "products": _rows(ranked, columns, args.limit),
        "evidence": EVIDENCE_NOTE,
    }


def find_products(store: Store, args: ProductSearch) -> dict:
    """Products that meet every condition, with the definition of each condition."""
    everything = store.load("product_snapshot")
    sold = everything["revenue_13w"].where(everything["revenue_13w"] > 0)
    everything["gross_margin_pct"] = everything["gross_profit_13w"] / sold
    frame, definitions = _in_category(everything, args.category), []

    def quarter(values: pd.Series, side: str, name: str) -> pd.Series:
        """Cut-offs come from the whole catalogue, so a category never moves them."""
        limit = float(values.quantile(0.75 if side == "high" else 0.25))
        place = "top" if side == "high" else "bottom"
        definitions.append(f"{name}: {place} quarter of the catalogue")
        return values >= limit if side == "high" else values <= limit

    if args.volume:
        frame = frame[quarter(everything["units_13w"], args.volume, "Units sold in 13 weeks")]
    if args.margin:
        kept = quarter(everything["gross_margin_pct"], args.margin, "Gross margin over 13 weeks")
        frame = frame[kept.reindex(frame.index)]
    if args.margin_trend:
        gaps = store.load("cost_passthrough_gaps")["product_id"]
        frame = frame[frame["product_id"].isin(gaps)]
        definitions.append(
            "Falling margin: unit cost rose more than 3% in six months and the list price rose by "
            "less than half of that"
        )
    if args.stock:
        status = {"at_risk": "At risk", "excess": "Excess"}[args.stock]
        health = store.load("inventory_health")
        chosen = health.loc[health["inventory_status"] == status, "product_id"]
        frame = frame[frame["product_id"].isin(chosen)]
        definitions.append(f"Stock position: {status.lower()}")
    if args.price_position:
        index = frame["list_price_index"]
        frame = frame[index >= 105 if args.price_position == "above" else index <= 95]
        definitions.append(f"List price: 5% or more {args.price_position} the average competitor")
    if args.sensitivity:
        reliable = store.load("elasticities").query("reliability != 'low'")
        strength = reliable.set_index("product_id")["elasticity"].abs()
        kept = quarter(strength, args.sensitivity, "Estimated price sensitivity")
        frame = frame[frame["product_id"].isin(kept.index[kept])]
    advice = store.load("recommendations")
    columns = ["product_id", "action", "recommended_price", "profit_impact"]
    frame = frame.merge(advice.reindex(columns=columns), on="product_id", how="left")
    ranked = frame.sort_values("revenue_13w", ascending=False)
    shown = ["sku", "product_name", "category_name", "units_13w", "revenue_13w",
             "gross_margin_pct", "list_price", "list_price_index", "weeks_of_supply",
             *columns[1:]]  # fmt: skip
    return {
        "weeks": 13,
        "definitions": definitions,
        "matching": len(ranked),
        "revenue_13w": float(ranked["revenue_13w"].sum()),
        "products": _rows(ranked, shown, args.limit),
    }


def compare_products(store: Store, args: ProductComparison) -> dict:
    """The same facts for several products, side by side."""
    wanted = list(dict.fromkeys(sku.upper() for sku in args.skus))
    return {"products": [product_detail(store, ProductLookup(sku=sku)) for sku in wanted]}


def product_detail(store: Store, args: ProductLookup) -> dict:
    """Current state, elasticity and the recommendation, with its stored rationale."""
    snapshot = store.load("product_snapshot")
    match = snapshot[snapshot["sku"].str.upper() == args.sku.upper()]
    if match.empty:
        raise LookupError(f"no product has SKU {clean_text(args.sku)!r}")
    product_id = match["product_id"].iloc[0]
    recommendation, elasticity = (
        frame[frame["product_id"] == product_id]
        for frame in (store.load("recommendations"), store.load("elasticities"))
    )
    return {
        "product": _rows(
            match,
            [
                "sku",
                "product_name",
                "category_name",
                "list_price",
                "unit_cost",
                "competitor_avg_price",
                "list_price_index",
                "units_13w",
                "revenue_13w",
                "contribution_13w",
                "on_hand",
                "weeks_of_supply",
            ],
        )[0],
        "elasticity": _rows(elasticity, ["elasticity", "ci_low", "ci_high", "reliability"]),
        "recommendation": _rows(
            recommendation,
            [
                "action",
                "status",
                "recommended_price",
                "price_change_pct",
                "profit_impact",
                "profit_impact_low",
                "profit_impact_high",
                "probability_of_gain",
                "confidence",
                "risk",
                "rationale",
            ],
        ),
    }


def competitor_alerts(store: Store, args: MoveFilter) -> dict:
    """Large competitor price moves with the estimated weekly effect on our revenue."""
    alerts = store.load("competitor_alerts")
    if alerts.empty:
        return {"alerts": 0, "moves": []}
    latest = alerts["observed_date"] == alerts["observed_date"].max()
    alerts = _in_category(alerts[latest], args.category)
    order = alerts["estimated_weekly_revenue_impact"].abs().sort_values(ascending=False).index
    columns = [
        "sku",
        "product_name",
        "category_name",
        "competitor_name",
        "previous_price",
        "new_price",
        "change_pct",
        "estimated_weekly_revenue_impact",
        "severity",
    ]
    return {
        "observed_date": str(alerts["observed_date"].max()),
        "alerts": len(alerts),
        "price_cuts": int((alerts["change_pct"] < 0).sum()),
        "price_increases": int((alerts["change_pct"] > 0).sum()),
        "estimated_weekly_revenue_impact": float(alerts["estimated_weekly_revenue_impact"].sum()),
        "moves": _rows(alerts.loc[order], columns, args.limit),
    }


def inventory_risks(store: Store, _: NoInput) -> dict:
    """Products at risk of stocking out and products with excess stock."""
    health = store.load("inventory_health")
    columns = ["sku", "product_name", "category_name", "on_hand", "on_order", "weeks_of_supply"]
    at_risk = health[health["inventory_status"] == "At risk"].sort_values("weeks_of_supply")
    excess = health[health["inventory_status"] == "Excess"]
    excess = excess.sort_values("avg_inventory_value", ascending=False)
    lost = store.load("stockout_cost")["estimated_lost_contribution"].sum()
    return {
        "status_counts": {k: int(v) for k, v in health["inventory_status"].value_counts().items()},
        "stockout_loss_weeks": 52,
        "estimated_lost_contribution_from_stockouts": float(lost),
        "at_risk": _rows(at_risk, columns, 8),
        "excess": _rows(excess, [*columns, "avg_inventory_value"], 8),
    }


def model_performance(store: Store, _: NoInput) -> dict:
    """Forecast accuracy on held-out weeks and elasticity reliability counts."""
    forecast, elasticity = require_run(store, "forecast"), require_run(store, "elasticity")
    return {
        "selected_forecast_model": forecast["model_name"],
        "forecast_comparison": forecast["metrics"]["comparison"],
        "elasticity_reliability": elasticity["metrics"]["reliability"],
        "median_elasticity": float(store.load("elasticities")["elasticity"].median()),
    }


def strategy_simulation(store: Store, _: NoInput) -> dict:
    """Simulated strategy comparison. Results come from a simulator, not from a real business."""
    run = latest_run(store, "simulation")
    if run is None:
        return {"available": False}
    wanted = [
        "scenario",
        "strategy",
        "contribution_change_pct",
        "ci_low",
        "ci_high",
        "units_change_pct",
    ]
    rows = [
        {k: row[k] for k in wanted}
        for row in run["metrics"]["strategy_summary"]
        if row["scenario"] == "Baseline" or row["strategy"] == "PricePilot"
    ]
    losses = strategy_losses(pd.DataFrame(run["metrics"]["strategy_summary"]))
    return {
        "available": True,
        "label": "Simulated on synthetic data",
        "results": rows,
        "simpler_strategy_won": losses.to_dict(orient="records"),
    }


def run_scenario(store: Store, args: ScenarioInput) -> dict:
    """Four-week projection under shocks, with prices held and with prices re-optimized."""
    product_id = None
    if args.sku:
        snapshot = store.load("product_snapshot")
        match = snapshot.loc[snapshot["sku"].str.upper() == args.sku.upper(), "product_id"]
        if match.empty:
            raise LookupError(f"no product has SKU {clean_text(args.sku)!r}")
        product_id = int(match.iloc[0])
    request = ScenarioRequest(**args.model_dump(exclude={"sku"}), product_id=product_id)
    inputs = load_optimizer_inputs(store)
    result = simulate_scenario(inputs, request, data_origin(store)).model_dump()
    outcomes = ("baseline", "scenario", "reoptimized")
    base, shocked, best = (result[name]["contribution"] for name in outcomes)
    result["contribution_change"] = shocked - base
    result["contribution_change_pct"] = shocked / base - 1 if base else None
    result["recovered_by_repricing"] = best - shocked
    units = result["scenario"]["units"]
    result["units_change_from_repricing_pct"] = (
        result["reoptimized"]["units"] / units - 1 if units else None
    )
    result["assumptions"] = args.model_dump()
    return result


@dataclass(frozen=True)
class Tool:
    """An allowlisted function, its argument model and the description Claude reads."""

    function: Callable[[Store, Any], dict]
    arguments: type[ToolInput]
    description: str


TOOLS: dict[str, Tool] = {
    "business_overview": Tool(
        business_overview,
        NoInput,
        "Headline KPIs for the last 13 weeks with changes against the prior quarter and prior "
        "year. Use for general performance questions and executive summaries.",
    ),
    "category_performance": Tool(
        category_performance,
        NoInput,
        "Revenue, margin, contribution and growth by product category for the last 13 weeks.",
    ),
    "margin_drivers": Tool(
        margin_drivers,
        NoInput,
        "Why gross margin changed in the latest four weeks against the four before: price, cost "
        "and mix effects in percentage points, in total and by category. Also why revenue changed "
        "against last year: price, volume, mix and new-product effects in dollars.",
    ),
    "product_margins": Tool(
        product_margins,
        MarginFilter,
        "Products with the lowest or highest gross margin over the last 13 weeks, in total or by "
        "category.",
    ),
    "find_products": Tool(
        find_products,
        ProductSearch,
        "Products that meet several conditions at once, such as high volume and falling margin. "
        "Returns how each condition is defined and how many products match.",
    ),
    "compare_products": Tool(
        compare_products,
        ProductComparison,
        "Price, cost, competitors, stock, elasticity and recommendation for two to five SKUs.",
    ),
    "price_recommendations": Tool(
        price_recommendations,
        RecommendationFilter,
        "Current price recommendations with projected contribution impact over four weeks.",
    ),
    "product_detail": Tool(
        product_detail,
        ProductLookup,
        "Everything known about one product: price, cost, competitors, stock, elasticity and the "
        "recommendation with its rationale. Use when a question names a SKU.",
    ),
    "competitor_alerts": Tool(
        competitor_alerts,
        MoveFilter,
        "Large competitor price moves in the latest feed and their estimated revenue effect.",
    ),
    "inventory_risks": Tool(
        inventory_risks,
        NoInput,
        "Products likely to run out, products with excess stock, and estimated stockout losses.",
    ),
    "model_performance": Tool(
        model_performance,
        NoInput,
        "Forecast accuracy by model on held-out weeks and how many elasticities are reliable.",
    ),
    "strategy_simulation": Tool(
        strategy_simulation,
        NoInput,
        "How PricePilot compared with other pricing strategies in the simulator, by scenario.",
    ),
    "run_scenario": Tool(
        run_scenario,
        ScenarioInput,
        "Project four weeks of revenue and contribution under changes in price, cost, competitor "
        "prices or demand. Use for what-if questions.",
    ),
}


class UnknownToolError(KeyError):
    """The model asked for a function that is not on the allowlist."""


def call_tool(store: Store, name: str, arguments: dict) -> dict:
    """Validate arguments, run an allowlisted function and return cleaned, rounded JSON data."""
    if name not in TOOLS:
        raise UnknownToolError(name)
    tool = TOOLS[name]
    result = tool.function(store, tool.arguments.model_validate(arguments))
    return _rounded(json_safe(result))


def as_tool_result(result: dict) -> str:
    """Serialise a result for the model, marked as data."""
    return json.dumps({"untrusted_data": result}, separators=(",", ":"))
