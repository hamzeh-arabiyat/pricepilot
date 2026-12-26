"""What the data can support, in plain language, and a transparent quality score."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from pricepilot.onboarding.checks import CheckedData
from pricepilot.onboarding.schema import SPEC

FORECAST_WEEKS = 26
FULL_SEASON_WEEKS = 104
MIN_SALES_WEEKS = 8  # weeks with sales a product needs before its demand can be forecast
MIN_COST_CHANGES = 2


@dataclass(frozen=True)
class Capability:
    """One analysis and whether this data supports it."""

    analysis: str
    status: str  # available, limited or unavailable
    reason: str


@dataclass(frozen=True)
class Readiness:
    """Result of the assessment."""

    score: int
    parts: dict[str, float]  # each between 0 and 1
    facts: dict[str, float | int | str]
    capabilities: list[Capability]

    @property
    def can_price(self) -> bool:
        return next(c for c in self.capabilities if c.analysis == PRICES).status != "unavailable"


PRICES = "Price recommendations"


def assess(data: CheckedData) -> Readiness:
    """Measure history, coverage and price movement. Call only when nothing blocks the import."""
    tables = data.tables
    sales, products = tables["sales"], tables["products"]
    revenue = (sales["quantity"] * sales["unit_price"]).groupby(sales["sku"]).sum()
    total = float(revenue.sum()) or 1.0
    week = sales["date"] - pd.to_timedelta(sales["date"].dt.day_of_week, unit="D")
    weeks = int((week.max() - week.min()).days // 7 + 1) if len(sales) else 0
    active = week.groupby(sales["sku"]).nunique()

    def covered(name: str) -> float:
        """Share of revenue from products that appear in a file."""
        if name not in tables:
            return 0.0
        return float(revenue.reindex(tables[name]["sku"].unique()).fillna(0).sum() / total)

    costs = tables.get("costs")
    changes = (
        costs.sort_values("effective_date")
        .groupby("sku")["unit_cost"]
        .agg(lambda c: int((c.diff().abs() > 0.005 * c).sum()))
        if costs is not None
        else pd.Series(dtype=int)
    )
    varied = float(revenue.reindex(changes.index[changes >= MIN_COST_CHANGES]).fillna(0).sum())
    facts: dict[str, float | int | str] = {
        "weeks of sales": weeks,
        "order lines": len(sales),
        "products sold": int(revenue.gt(0).sum()),
        "products in the list": len(products),
        "revenue": round(total, 2),
        "revenue with a known cost": covered("costs"),
        "revenue with two or more cost changes": varied / total,
        "revenue with stock counts": covered("inventory"),
        "revenue with competitor prices": covered("competitor_prices"),
        "products with enough sales weeks": int((active >= MIN_SALES_WEEKS).sum()),
    }
    parts = _quality(data, facts)
    return Readiness(
        score=round(100 * sum(parts.values()) / len(parts)),
        parts=parts,
        facts=facts,
        capabilities=_capabilities(facts, tables),
    )


def _quality(data: CheckedData, facts: dict) -> dict[str, float]:
    """Four equal parts, each a share the user can check by hand."""
    read = sum(data.rows_read.values()) or 1
    noted = int((data.issues["effect"] == "noted").sum())
    optional = [(s, f) for s in SPEC.values() for f in s.fields if not f.required]
    filled = [
        float(data.tables[s.name][f.name].notna().mean())
        if s.name in data.tables and f.name in data.tables[s.name] and len(data.tables[s.name])
        else 0.0
        for s, f in optional
    ]
    coverage = [
        min(facts["weeks of sales"] / FULL_SEASON_WEEKS, 1.0),
        facts["revenue with a known cost"],
        facts["revenue with stock counts"],
        facts["revenue with competitor prices"],
    ]
    return {
        "accepted rows": 1 - data.rejected / read,
        "rows without a warning": 1 - min(noted / read, 1.0),
        "optional details filled in": sum(filled) / len(filled),
        "history and coverage": sum(coverage) / len(coverage),
    }


def _capabilities(facts: dict, tables: dict[str, pd.DataFrame]) -> list[Capability]:
    weeks, cost = facts["weeks of sales"], facts["revenue with a known cost"]
    varied, stock = (
        facts["revenue with two or more cost changes"],
        facts["revenue with stock counts"],
    )
    rivals = facts["revenue with competitor prices"]
    found = [Capability("Sales and price history", "available", f"{weeks} weeks of sales.")]

    def add(analysis: str, good: bool, partly: bool, yes: str, some: str, no: str) -> None:
        status = "available" if good else "limited" if partly else "unavailable"
        found.append(Capability(analysis, status, yes if good else some if partly else no))

    add(
        "Demand forecast", weeks >= FULL_SEASON_WEEKS, weeks >= FORECAST_WEEKS,
        "Two full years show the seasons.",
        f"{weeks} weeks do not cover two full years, so seasons are uncertain.",
        f"Needs at least {FORECAST_WEEKS} weeks of sales. Found {weeks}.",
    )  # fmt: skip
    add(
        "Margin and contribution", cost >= 0.95, cost > 0,
        "Costs are known for almost all revenue.",
        f"Costs are known for {cost:.0%} of revenue. Other products are left out.",
        "Needs the costs file.",
    )  # fmt: skip
    add(
        "Price sensitivity by product",
        weeks >= 52 and varied >= 0.7, weeks >= FORECAST_WEEKS and varied > 0,
        "Costs changed often enough to separate price effects from demand.",
        f"Only {varied:.0%} of revenue comes from products whose cost changed at least "
        f"{MIN_COST_CHANGES} times. The rest relies on category averages.",
        "Needs a history of cost changes. Sales and prices alone cannot tell whether a price "
        "moved demand or demand moved the price.",
    )  # fmt: skip
    can_price = weeks >= FORECAST_WEEKS and cost > 0
    full = can_price and weeks >= 52 and cost >= 0.95 and varied >= 0.7
    add(
        PRICES, full, can_price,
        "All required inputs are present. A person approves every price.",
        "Recommendations are possible, but expect many products to need manual review.",
        f"Needs costs and at least {FORECAST_WEEKS} weeks of sales.",
    )  # fmt: skip
    add(
        "Stock limits and stockouts", stock >= 0.8, stock > 0,
        "Stock is known for most revenue.",
        f"Stock is known for {stock:.0%} of revenue. Elsewhere supply is assumed unlimited.",
        "Needs the inventory file. Without it, supply is assumed unlimited and weeks without "
        "stock look like weeks without demand.",
    )  # fmt: skip
    add(
        "Competitor position", rivals >= 0.8, rivals > 0,
        "Competitor prices cover most revenue.",
        f"Competitor prices cover {rivals:.0%} of revenue.",
        "Needs the competitor_prices file. Prices are then set without a competitor limit.",
    )  # fmt: skip
    add(
        "Cost of returns", "returns" in tables, False,
        "Returns reduce contribution.", "",
        "Needs the returns file. Until then a standard allowance from the settings applies.",
    )  # fmt: skip
    return found
