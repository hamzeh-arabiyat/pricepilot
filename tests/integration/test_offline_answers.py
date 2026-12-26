"""Every offline template on real pipeline output, and the live report path."""

import json

import pytest

from pricepilot.ai.assistant import Assistant
from pricepilot.ai.grounding import unsupported_numbers
from pricepilot.ai.offline import WEEKLY_CALLS, choose_plan
from pricepilot.ai.schemas import Usage
from pricepilot.ai.tools import call_tool
from pricepilot.ai.usage import DatabaseLedger
from pricepilot.config import Settings
from tests.unit.test_ai import ScriptedClient, says

pytestmark = pytest.mark.integration

QUESTIONS = [
    "Give me an executive summary",
    "Which prices should we raise?",
    "What did competitors do?",
    "Why did gross margin change?",
    "Which categories are most profitable?",
    "Which stock is at risk?",
    "How accurate is the forecast?",
    "Compare pricing strategies",
    "What if supplier costs rise 15%?",
    "What if we cut brake pad prices by 5%?",
    "Which products have the lowest margin?",
    "Which tires have the highest margin?",
    "How are batteries doing in the Midwest?",
    "Which filter prices should we raise?",
    "Which prices should we lower?",
    "Which products need manual review?",
    "Show me the pending recommendations",
    "Which high-volume products are losing margin?",
    "Which slow-moving products have excess stock?",
    "Which price-sensitive tires are priced above competitors?",
    "Compare tires and batteries",
    "Which category has the lowest margin?",
    "What if costs rise 10% and competitors raise prices by 4%?",
]


@pytest.fixture(scope="module")
def assistant(store) -> Assistant:
    return Assistant(store, Settings(_env_file=None, ai_enabled=False))


@pytest.mark.parametrize("question", QUESTIONS)
def test_every_figure_in_an_offline_answer_is_grounded(assistant, store, question: str) -> None:
    result = assistant.ask(question)
    sources = [call_tool(store, name, args) for name, args in choose_plan(question)[0]]
    assert result.sources
    assert unsupported_numbers(result.answer.text(), [*sources, question]) == []


@pytest.mark.parametrize("action", ["increase", "maintain", "manual_review"])
def test_product_answers_for_each_action(assistant, store, action: str) -> None:
    frame = store.load("recommendations")
    product = frame[frame["action"] == action].iloc[0]
    result = assistant.ask(f"Tell me about {product['sku']}")
    assert product["product_name"] in result.answer.headline
    assert result.answer.summary == product["rationale"]


def test_unknown_sku_is_reported(assistant) -> None:
    assert "ZZZ-9999" in assistant.ask("What about ZZZ-9999?").answer.headline


def test_weekly_report_is_grounded(assistant, store) -> None:
    report = assistant.weekly_report()
    evidence = [call_tool(store, name, {}) for name in WEEKLY_CALLS]
    assert unsupported_numbers(report.answer.text(), evidence) == []


def test_live_weekly_report_uses_supplied_evidence(store) -> None:
    body = {
        "headline": "A steady week.",
        "performance": "See the overview.",
        "margin_drivers": "Mix mattered most.",
        "competitor_activity": "Rivals were active.",
        "recommendations": "Several changes are proposed.",
        "risks": ["Stockouts."],
        "decisions_needed": ["Review pending items."],
    }
    client = ScriptedClient(says(body))
    live = Assistant(store, Settings(_env_file=None, ai_enabled=True), client)
    result = live.weekly_report()
    assert result.mode == "live"
    assert result.sources == list(WEEKLY_CALLS)
    prompt = client.requests[0]["messages"][0]["content"]
    assert set(json.loads(prompt[prompt.index("{") :])["untrusted_data"]) == set(WEEKLY_CALLS)


def test_database_ledger_adds_up_todays_spend(trained) -> None:
    ledger = DatabaseLedger(trained)
    before = ledger.spent_today()
    ledger.record("claude-opus-5-6", "assistant_v1", Usage(cost_usd=0.25), "ok")
    assert ledger.spent_today() == pytest.approx(before + 0.25)


def test_a_what_if_about_one_category_leaves_the_others_out(assistant, store) -> None:
    """Regression: a question about brake pads was once applied to the whole catalogue."""
    calls, *_ = choose_plan("What if we cut brake pad prices by 5%?")
    assert calls == [("run_scenario", {"price_change": -0.05, "category": "Brake Components"})]
    snapshot = store.load("product_snapshot")
    brakes = int((snapshot["category_name"] == "Brake Components").sum())
    answer = assistant.ask("What if we cut brake pad prices by 5%?").answer
    assert answer.headline.startswith("Brake Components: ")
    assert f"Products included: {brakes:,}." in answer.key_points


def test_margin_ranking_answers_the_question_asked(assistant, store) -> None:
    sold = store.load("product_snapshot").query("revenue_13w > 0")
    margin = (sold["gross_profit_13w"] / sold["revenue_13w"]).set_axis(sold["sku"])
    assert (
        margin.idxmin() in assistant.ask("Which products have the lowest margin?").answer.headline
    )
    assert margin.idxmax() in assistant.ask("Which products have the best margin?").answer.headline


def test_product_search_applies_every_condition(assistant, store) -> None:
    result = call_tool(store, "find_products", {"volume": "high", "margin_trend": "falling",
                                                "limit": 20})  # fmt: skip
    snapshot = store.load("product_snapshot").set_index("sku")
    gaps = set(store.load("cost_passthrough_gaps")["sku"])
    cut = snapshot["units_13w"].quantile(0.75)
    expected = {sku for sku in gaps if snapshot.at[sku, "units_13w"] >= cut}
    assert result["matching"] == len(expected)
    assert {p["sku"] for p in result["products"]} <= expected
    answer = assistant.ask("Which high-volume products are losing margin?").answer
    assert "top quarter" in answer.summary


def test_a_list_of_cuts_holds_only_cuts(assistant, store) -> None:
    result = assistant.ask("Which prices should we lower?")
    frame = store.load("recommendations")
    cuts = frame[frame["action"] == "decrease"]
    word = "is 1 proposed" if len(cuts) == 1 else f"are {len(cuts)} proposed"
    assert word in result.answer.headline
    assert "price cut" in result.answer.headline
    assert result.read_as == "recommendations: decrease"


def test_products_are_compared_side_by_side(assistant, store) -> None:
    first, second = store.load("product_snapshot")["sku"].head(2)
    result = assistant.ask(f"Compare {first} and {second}")
    assert result.sources == ["compare_products"]
    assert [p.split(":")[0] for p in result.answer.key_points] == [first, second]


def test_a_what_if_about_one_product_covers_one_product(assistant, store) -> None:
    sku = store.load("product_snapshot")["sku"].iloc[0]
    result = assistant.ask(f"What if we raise {sku} by 5%?")
    assert result.answer.headline.startswith(f"{sku} only: With our prices +5.0%")
    assert "Products included: 1." in result.answer.key_points


def test_follow_ups_keep_the_earlier_question(assistant) -> None:
    first = assistant.ask("What if we raise tire prices 5%?")
    second = assistant.ask("And for batteries?", first.question)
    third = assistant.ask("What about 8%?", second.question)
    assert second.read_as == "what if: our prices +5%, for Batteries, next four weeks"
    assert third.read_as == "what if: our prices +8%, for Batteries, next four weeks"


@pytest.mark.parametrize("question", ["What will revenue be in 2030?", "Sales for next year?"])
def test_other_periods_are_declined(assistant, question: str) -> None:
    result = assistant.ask(question)
    assert "no figures for other periods" in result.answer.headline
    assert "$" not in result.answer.text()


def test_regional_questions_say_the_answer_is_not_regional(assistant) -> None:
    answer = assistant.ask("How are batteries doing in the Midwest?").answer
    assert answer.headline.startswith("Batteries")
    assert "cannot split answers by region" in answer.risks[0]
