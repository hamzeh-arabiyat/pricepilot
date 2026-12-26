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
    calls, _ = choose_plan("What if we cut brake pad prices by 5%?")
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


@pytest.mark.parametrize("question", ["What will revenue be in 2030?", "Sales for next year?"])
def test_other_periods_are_declined(assistant, question: str) -> None:
    result = assistant.ask(question)
    assert "no figures for other periods" in result.answer.headline
    assert "$" not in result.answer.text()


def test_regional_questions_say_the_answer_is_not_regional(assistant) -> None:
    answer = assistant.ask("How are batteries doing in the Midwest?").answer
    assert answer.headline.startswith("Batteries")
    assert "cannot split answers by region" in answer.risks[0]
