"""Deterministic answers built from templates over the same allowlisted functions.

No language model is involved. Keyword rules choose a topic and every figure is formatted
straight from a function result. This is the default mode, and the fallback when a live call
fails.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from pricepilot.ai.schemas import AssistantAnswer, WeeklyReport
from pricepilot.ai.tools import call_tool
from pricepilot.services.store import Store

Results = dict[str, dict]

SKU = re.compile(r"\b[A-Za-z]{3}-\d{4}\b")
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|percent)")
_DOWN = re.compile(r"\b(cuts?|drops?|falls?|lower|decreases?|reduce|down|less)\b")
_SCENARIO = re.compile(r"\b(what if|what happens|scenario|simulate|suppose|if (?:we|our|the))\b")

# First match wins, so specific topics come before general ones.
TOPICS: tuple[tuple[str, str], ...] = (
    ("strategies", r"strateg|backtest|cost-plus|compare.*(pricing|approach)"),
    ("models", r"forecast|accura|model|elasticit|reliab|wape"),
    ("competitors", r"competitor|rival|undercut|market price"),
    ("inventory", r"inventor|stock|supply|run(ning)? out"),
    ("margin", r"margin|why|driver|cost"),
    ("categories", r"categor|segment|which products? .*(profitab|perform)"),
    ("recommendations", r"recommend|price|pricing|raise|increase|decrease|review|approve"),
    ("overview", r"overview|summary|summari|perform|revenue|sales|profit|week|quarter|business"),
)
SUPPORTED = (
    "Ask about performance, margin drivers, categories, price recommendations, a product by SKU, "
    "competitor moves, inventory, model accuracy, simulated strategies or a what-if scenario."
)


def money(value: float, signed: bool = False) -> str:
    """Whole dollars with separators."""
    sign = "-" if value < 0 else "+" if signed else ""
    return f"{sign}${abs(value):,.0f}"


def pct(value: float | None, signed: bool = False) -> str:
    """A fraction as a percentage with one decimal."""
    if value is None:
        return "n/a"
    return f"{value:+.1%}" if signed else f"{value:.1%}"


def _points(value: float) -> str:
    return f"{value:+.2f} percentage points"


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _overview(r: Results) -> AssistantAnswer:
    metrics = r["business_overview"]["metrics"]
    totals = r["price_recommendations"]["totals"]
    revenue, contribution = metrics["revenue"], metrics["contribution"]
    margin, stockouts = metrics["gross_margin_pct"], metrics["stockout_rate"]
    return AssistantAnswer(
        headline=f"Revenue over the last 13 weeks was {money(revenue['value'])}, "
        f"{pct(revenue['vs_prior_year'], True)} on the same quarter last year.",
        summary=f"Contribution was {money(contribution['value'])} "
        f"({pct(contribution['vs_prior_year'], True)} on last year). Gross margin was "
        f"{pct(margin['value'])}, a change of {_points(margin['vs_prior_year'] * 100)}.",
        key_points=[
            f"Units sold: {metrics['units']['value']:,.0f} "
            f"({pct(metrics['units']['vs_prior_year'], True)} on last year).",
            f"Average selling price: ${metrics['avg_selling_price']['value']:,.2f} "
            f"({pct(metrics['avg_selling_price']['vs_prior_year'], True)} on last year).",
            f"Price realization: {pct(metrics['price_realization']['value'])} of list price.",
            f"The optimizer proposes {_plural(totals['increase'], 'increase')} and "
            f"{_plural(totals['decrease'], 'decrease')}, worth a projected "
            f"{money(totals['profit_impact'], True)} of contribution over four weeks.",
        ],
        risks=[
            f"{pct(stockouts['value'])} of product-region weeks ended out of stock.",
            f"{_plural(totals['manual_review'], 'product')} need a manual pricing review.",
        ],
        next_steps=["Review the pending recommendations, largest contribution impact first."],
    )


def _recommendations(r: Results) -> AssistantAnswer:
    data = r["price_recommendations"]
    totals, products = data["totals"], data["products"]
    moves = [p for p in products if p["action"] in ("increase", "decrease")]
    return AssistantAnswer(
        headline=f"The optimizer proposes {_plural(totals['increase'], 'price increase')} and "
        f"{_plural(totals['decrease'], 'decrease')}, worth a projected "
        f"{money(totals['profit_impact'], True)} of contribution over four weeks.",
        summary=f"{_plural(totals['maintain'], 'product')} should hold price and "
        f"{_plural(totals['manual_review'], 'product')} need a person to decide. The proposed "
        f"changes would move total units by {pct(totals['units_change_pct'], True)}.",
        key_points=[
            f"{p['product_name']} ({p['sku']}): {p['action']} from ${p['current_price']:,.2f} to "
            f"${p['recommended_price']:,.2f}, projected {money(p['profit_impact'], True)} "
            f"(90% range {money(p['profit_impact_low'], True)} to "
            f"{money(p['profit_impact_high'], True)})."
            for p in moves[:5]
        ],
        risks=[
            "Impacts are model estimates. Actual demand response may differ.",
            "Competitors may react to price changes, which the projection does not include.",
        ],
        next_steps=["Approve or reject pending items on the Pricing Intelligence page."],
    )


def _product(r: Results) -> AssistantAnswer:
    data = r["product_detail"]
    product = data["product"]
    name = f"{product['product_name']} ({product['sku']})"
    points = [
        f"List price ${product['list_price']:,.2f}, unit cost ${product['unit_cost']:,.2f}.",
        f"Stock on hand: {product['on_hand']:,.0f} units.",
    ]
    if product["price_index"] is not None:
        points.append(
            f"Average competitor price ${product['competitor_avg_price']:,.2f}, "
            f"price index {product['price_index']:.0f}."
        )
    if data["elasticity"]:
        e = data["elasticity"][0]
        points.append(
            f"Estimated elasticity {e['elasticity']:.2f} (95% interval {e['ci_low']:.2f} to "
            f"{e['ci_high']:.2f}), {e['reliability']} reliability."
        )
    if not data["recommendation"]:
        return AssistantAnswer(
            headline=f"{name} has no current recommendation.",
            summary="No recommendation batch has been generated for this product yet.",
            key_points=points,
            risks=[],
            next_steps=["Generate recommendations."],
        )
    rec = data["recommendation"][0]
    verb = {
        "increase": "raise the price",
        "decrease": "cut the price",
        "maintain": "hold the price",
        "manual_review": "send to manual review",
    }[rec["action"]]
    return AssistantAnswer(
        headline=f"{name}: {verb}"
        + (
            f" to ${rec['recommended_price']:,.2f} ({pct(rec['price_change_pct'], True)})."
            if rec["action"] in ("increase", "decrease")
            else "."
        ),
        summary=rec["rationale"],
        key_points=points,
        risks=[f"Risk is rated {rec['risk']} and confidence {rec['confidence']}."],
        next_steps=[]
        if rec["status"] == "no_action"
        else [f"Recommendation status: {rec['status']}."],
    )


def _competitors(r: Results) -> AssistantAnswer:
    data = r["competitor_alerts"]
    if not data["alerts"]:
        return AssistantAnswer(
            headline="No large competitor price moves were found in the latest feed.",
            summary="Moves are flagged when a competitor changes a price materially.",
            key_points=[],
            risks=[],
            next_steps=[],
        )
    return AssistantAnswer(
        headline=f"Competitors made {_plural(data['alerts'], 'large price move')} in the latest "
        f"feed ({data['observed_date']}).",
        summary=f"{data['price_cuts']} were cuts and {data['price_increases']} were increases. "
        "The estimated combined effect on our weekly revenue is "
        f"{money(data['estimated_weekly_revenue_impact'], True)}.",
        key_points=[
            f"{m['competitor_name']} moved {m['product_name']} ({m['sku']}) from "
            f"${m['previous_price']:,.2f} to ${m['new_price']:,.2f} "
            f"({pct(m['change_pct'], True)}), estimated effect "
            f"{money(m['estimated_weekly_revenue_impact'], True)} a week."
            for m in data["moves"][:5]
        ],
        risks=["A single scraped price can be wrong. Confirm large moves before reacting."],
        next_steps=["Check the flagged products on the Competitor Intelligence page."],
    )


def _margin(r: Results) -> AssistantAnswer:
    data = r["margin_drivers"]
    totals = data["totals_pp"]
    effects = {
        "price": totals["price_effect_pp"],
        "product cost": totals["cost_effect_pp"],
        "product mix": totals["mix_effect_pp"],
    }
    largest = max(effects, key=lambda k: abs(effects[k]))
    ranked = sorted(data["by_category"], key=lambda c: c["total_effect_pp"])
    return AssistantAnswer(
        headline=f"Gross margin moved from {pct(data['gross_margin_previous'])} to "
        f"{pct(data['gross_margin_current'])} between the previous four weeks and the "
        "latest four.",
        summary=f"The largest driver was {largest} ({_points(effects[largest])}). Price "
        f"contributed {_points(effects['price'])}, product cost "
        f"{_points(effects['product cost'])} and mix {_points(effects['product mix'])}.",
        key_points=[
            f"{c['category_name']}: {_points(c['total_effect_pp'])} of the total change."
            for c in [*ranked[:2], *ranked[-2:]]
        ],
        risks=["This is an accounting breakdown. It shows what moved, not the underlying cause."],
        next_steps=["Check products whose cost rose faster than their price."],
    )


def _categories(r: Results) -> AssistantAnswer:
    rows = r["category_performance"]["categories"]
    top, weakest = rows[0], min(rows, key=lambda c: c["gross_margin_pct"])
    return AssistantAnswer(
        headline=f"{top['category_name']} contributes the most: {money(top['contribution'])}, or "
        f"{pct(top['contribution_share'])} of total contribution.",
        summary=f"{weakest['category_name']} has the lowest gross margin at "
        f"{pct(weakest['gross_margin_pct'])}. Figures cover the last 13 weeks.",
        key_points=[
            f"{c['category_name']}: revenue {money(c['revenue'])}, gross margin "
            f"{pct(c['gross_margin_pct'])}, revenue {pct(c['revenue_yoy'], True)} on last year."
            for c in rows[:5]
        ],
        risks=[],
        next_steps=["Open the Executive Overview page for the full category table."],
    )


def _inventory(r: Results) -> AssistantAnswer:
    data = r["inventory_risks"]
    risk = data["status_counts"].get("At risk", 0)
    excess = data["status_counts"].get("Excess", 0)
    return AssistantAnswer(
        headline=f"{_plural(risk, 'product')} may run out and {excess} carry excess stock.",
        summary="Stockouts cost an estimated "
        f"{money(data['estimated_lost_contribution_from_stockouts'])} of contribution over the "
        "past 52 weeks.",
        key_points=[
            f"{p['product_name']} ({p['sku']}): {p['weeks_of_supply']:.1f} weeks of supply left."
            for p in data["at_risk"][:3]
        ]
        + [
            f"{p['product_name']} ({p['sku']}): {p['weeks_of_supply']:.1f} weeks of supply, "
            f"{money(p['avg_inventory_value'])} tied up."
            for p in data["excess"][:2]
        ],
        risks=["Lost sales are estimated, because demand is not observed during a stockout."],
        next_steps=["Expedite items at risk. Consider the reduce-inventory objective for excess."],
    )


def _models(r: Results) -> AssistantAnswer:
    data = r["model_performance"]
    reliable = data["elasticity_reliability"]
    return AssistantAnswer(
        headline=f"The live forecast uses {data['selected_forecast_model']}.",
        summary="It was chosen by rolling-origin validation as the simplest model within one "
        "percent of the best error. Reliability of price elasticities: "
        + ", ".join(f"{count} {level}" for level, count in reliable.items())
        + ".",
        key_points=[
            f"{m['model']}: weighted error {pct(m['test_wape_4w'])} on held-out four-week "
            "product demand."
            for m in data["forecast_comparison"]
        ],
        risks=["Products with low elasticity reliability always go to manual review."],
        next_steps=["See the Model Performance and Governance page for diagnostics."],
    )


def _strategies(r: Results) -> AssistantAnswer:
    data = r["strategy_simulation"]
    if not data["available"]:
        return AssistantAnswer(
            headline="The strategy simulation has not been run yet.",
            summary="Run `pricepilot evaluate` to compare pricing strategies.",
            key_points=[],
            risks=[],
            next_steps=[],
        )
    baseline = [x for x in data["results"] if x["scenario"] == "Baseline"]
    own = next(x for x in baseline if x["strategy"] == "PricePilot")
    others = [x for x in baseline if x["strategy"] not in ("PricePilot", "Existing prices")]
    worst = min(
        (x for x in data["results"] if x["strategy"] == "PricePilot"),
        key=lambda x: x["contribution_change_pct"],
    )
    return AssistantAnswer(
        headline="In simulation, PricePilot changed contribution by "
        f"{pct(own['contribution_change_pct'], True)} against existing prices (95% interval "
        f"{pct(own['ci_low'], True)} to {pct(own['ci_high'], True)}).",
        summary="These are simulated results on synthetic data, not real business results. Units "
        f"changed by {pct(own['units_change_pct'], True)}.",
        key_points=[
            f"{x['strategy']}: {pct(x['contribution_change_pct'], True)} contribution, "
            f"{pct(x['units_change_pct'], True)} units."
            for x in others[:5]
        ],
        risks=[
            f"The weakest tested scenario for PricePilot was '{worst['scenario']}' at "
            f"{pct(worst['contribution_change_pct'], True)}.",
            *(
                f"{x['winner']} did better under '{x['scenario']}': "
                f"{pct(x['winner_contribution'], True)} contribution with units "
                f"{pct(x['winner_units'], True)}, against {pct(x['own_contribution'], True)} with "
                f"units {pct(x['own_units'], True)}."
                for x in data["simpler_strategy_won"][:3]
            ),
        ],
        next_steps=["Run a controlled price test before relying on any of these gains."],
    )


def _scenario(r: Results) -> AssistantAnswer:
    data = r["run_scenario"]
    names = {
        "price_change": "our prices",
        "cost_change": "supplier costs",
        "competitor_change": "competitor prices",
        "demand_change": "demand",
    }
    shocks = [
        f"{label} {pct(data['assumptions'][key], True)}"
        for key, label in names.items()
        if data["assumptions"][key]
    ]
    return AssistantAnswer(
        headline=f"With {' and '.join(shocks)}, projected four-week contribution changes by "
        f"{money(data['contribution_change'], True)} "
        f"({pct(data['contribution_change_pct'], True)}).",
        summary=f"Contribution goes from {money(data['baseline']['contribution'])} to "
        f"{money(data['scenario']['contribution'])}. Re-optimizing prices would change that by a "
        f"further {money(data['recovered_by_repricing'], True)} and units by "
        f"{pct(data['units_change_from_repricing_pct'], True)}.",
        key_points=[
            f"Revenue: {money(data['baseline']['revenue'])} to "
            f"{money(data['scenario']['revenue'])}.",
            f"Units: {data['baseline']['units']:,.0f} to {data['scenario']['units']:,.0f}.",
            f"Products included: {data['products']:,}.",
        ],
        risks=["This is a modeled projection that assumes current elasticities hold."],
        next_steps=["Explore other assumptions on the Scenario Simulator page."],
    )


Plan = tuple[list[tuple[str, dict]], Callable[[Results], AssistantAnswer]]
PLANS: dict[str, Plan] = {
    "overview": ([("business_overview", {}), ("price_recommendations", {})], _overview),
    "recommendations": ([("price_recommendations", {})], _recommendations),
    "competitors": ([("competitor_alerts", {})], _competitors),
    "margin": ([("margin_drivers", {})], _margin),
    "categories": ([("category_performance", {})], _categories),
    "inventory": ([("inventory_risks", {})], _inventory),
    "models": ([("model_performance", {})], _models),
    "strategies": ([("strategy_simulation", {})], _strategies),
}


def parse_scenario(question: str) -> dict[str, float] | None:
    """Read simple what-ifs such as "what if competitors cut prices by 10%"."""
    match = _PERCENT.search(question)
    if not match or not _SCENARIO.search(question):
        return None
    size = float(match.group(1)) / 100 * (-1 if _DOWN.search(question) else 1)
    if re.search(r"competitor|rival", question):
        shock, limit = "competitor_change", 0.5
    elif re.search(r"\bcosts?\b|supplier", question):
        shock, limit = "cost_change", 0.5
    elif re.search(r"demand|volume|traffic", question):
        shock, limit = "demand_change", 0.9
    elif re.search(r"\bprices?\b|\bpricing\b", question):
        shock, limit = "price_change", 0.5
    else:
        return None
    return {shock: size} if 0 < abs(size) <= limit else None


def choose_plan(question: str) -> Plan | None:
    """Pick the functions to call and the template to fill, or None when out of scope."""
    sku = SKU.search(question)
    if sku:
        return [("product_detail", {"sku": sku.group().upper()})], _product
    lowered = question.lower()
    scenario = parse_scenario(lowered)
    if scenario:
        return [("run_scenario", scenario)], _scenario
    for topic, pattern in TOPICS:
        if re.search(pattern, lowered):
            return PLANS[topic]
    return None


def answer_offline(store: Store, question: str) -> tuple[AssistantAnswer, list[str]]:
    """Answer from templates. Returns the answer and the functions used."""
    plan = choose_plan(question)
    if plan is None:
        return _out_of_scope("I can only help with this business's pricing data."), []
    calls, compose = plan
    try:
        results = {name: call_tool(store, name, arguments) for name, arguments in calls}
    except LookupError as exc:
        return _out_of_scope(f"No match: {exc.args[0]}."), []
    return compose(results), list(results)


def _out_of_scope(headline: str) -> AssistantAnswer:
    return AssistantAnswer(
        headline=headline, summary=SUPPORTED, key_points=[], risks=[], next_steps=[]
    )


WEEKLY_CALLS = (
    "business_overview",
    "margin_drivers",
    "competitor_alerts",
    "price_recommendations",
    "inventory_risks",
)


def weekly_report(results: Results) -> WeeklyReport:
    """Fill the weekly report template from the results of ``WEEKLY_CALLS``."""
    overview, margin = _overview(results), _margin(results)
    rivals, proposals = _competitors(results), _recommendations(results)
    stock = _inventory(results)
    totals = results["price_recommendations"]["totals"]
    return WeeklyReport(
        headline=overview.headline,
        performance=f"{overview.summary} {' '.join(overview.key_points[:3])}",
        margin_drivers=f"{margin.headline} {margin.summary}",
        competitor_activity=f"{rivals.headline} {rivals.summary}",
        recommendations=f"{proposals.headline} {proposals.summary}",
        risks=[overview.risks[0], stock.headline, *proposals.risks],
        decisions_needed=[
            f"Approve or reject {_plural(totals['pending'], 'pending recommendation')}.",
            f"Assign owners for {_plural(totals['manual_review'], 'manual-review product')}.",
        ],
    )
