"""How the offline assistant reads questions. A wrong reading is worse than asking back."""

import pytest

from pricepilot.ai.offline import choose_plan
from pricepilot.ai.questions import (
    Shocks,
    Unclear,
    complete_follow_up,
    find_categories,
    read_what_if,
)


@pytest.mark.parametrize(
    ("question", "changes"),
    [
        ("What if competitors cut prices by 10%?", {"competitor_change": -0.10}),
        ("What if our competitors lower their prices 10%?", {"competitor_change": -0.10}),
        ("what if costs rise 15 percent", {"cost_change": 0.15}),
        ("What if our supplier costs went up 7.5%?", {"cost_change": 0.075}),
        ("What if supplier prices increase 4%?", {"cost_change": 0.04}),
        ("what if demand falls 20%", {"demand_change": -0.20}),
        ("What if we raise prices 5%?", {"price_change": 0.05}),
        ("What if we lowered all prices by 3%?", {"price_change": -0.03}),
        ("What if our prices are 5% higher?", {"price_change": 0.05}),
        ("what if price +5%", {"price_change": 0.05}),
        ("what if costs -5%", {"cost_change": -0.05}),
        (
            "What if supplier costs rise 10% and competitors cut prices 5%?",
            {"cost_change": 0.10, "competitor_change": -0.05},
        ),
        (
            "What if we raise prices 5% while demand drops 10%?",
            {"price_change": 0.05, "demand_change": -0.10},
        ),
        ("Suppose costs rise 5%, demand falls 5%", {"cost_change": 0.05, "demand_change": -0.05}),
    ],
)
def test_clear_what_ifs(question: str, changes: dict[str, float]) -> None:
    reading = read_what_if(question)
    assert isinstance(reading, Shocks), reading
    assert reading.changes == pytest.approx(changes)


@pytest.mark.parametrize(
    "question",
    [
        "What if we raise tire prices 10% but cut brake prices 5%?",
        "What if costs rise 10% and prices 5%?",
        "What if we cut or raise prices 5%?",
        "What if competitors cut prices and we raise ours 5%?",
        "What if prices change 5%?",
        "What if costs do not rise 10%?",
        "What if we raise prices instead of cutting them 5%?",
        "What if we raise prices 5% or 10%?",
        "What if we raise prices to 60%?",
        "What if we raise prices 60%?",
        "What if costs rise 900%?",
        "What if we raise prices by $2?",
        "What if a rival leaves the market?",
        "What if we raise the price of brake-ish cleaner spray widgets 5%, or not?",
        "What if we raise the price of wiper blades 5%?",
        "What if we raise it 5%?",
        "What if costs rise 5% and supplier costs fall 3%?",
        "What if BRK-0001 and BRK-0002 rise 5%?",
    ],
)
def test_unclear_what_ifs_get_a_question_back(question: str) -> None:
    assert isinstance(read_what_if(question), Unclear)
    assert choose_plan(question).calls == []


@pytest.mark.parametrize(
    ("question", "call"),
    [
        ("Which high-volume products are losing margin?",
         ("find_products", {"volume": "high", "margin_trend": "falling"})),
        ("Which best sellers have thin margins?",
         ("find_products", {"volume": "high", "margin": "low"})),
        ("Show slow-moving products with excess stock",
         ("find_products", {"volume": "low", "stock": "excess"})),
        ("Which tires are priced above competitors?",
         ("find_products", {"category": "Tires", "price_position": "above"})),
        ("Which insensitive products are priced below the market?",
         ("find_products", {"price_position": "below", "sensitivity": "low"})),
        ("Which category has the lowest margin?", ("category_performance", {})),
        ("Which products have the lowest margin?", ("product_margins", {"order": "lowest"})),
        ("Which prices should we lower?", ("price_recommendations", {"action": "decrease"})),
        ("Which prices should we raise?", ("price_recommendations", {"action": "increase"})),
        ("Which prices should we raise or lower?", ("price_recommendations", {})),
        ("Which items need manual review?", ("price_recommendations", {"action": "manual_review"})),
        ("Show approved recommendations", ("price_recommendations", {"decision": "approved"})),
        ("What is waiting for approval in tires?",
         ("price_recommendations", {"category": "Tires", "decision": "pending"})),
        ("Compare BRK-0001 with TIR-0002",
         ("compare_products", {"skus": ["BRK-0001", "TIR-0002"]})),
        ("Compare tires and batteries", ("category_performance", {})),
        ("Why did margins fall?", ("margin_drivers", {})),
        ("Which products may run out?", ("inventory_risks", {})),
        ("What if we raise BRK-0001 by 5%?",
         ("run_scenario", {"price_change": 0.05, "sku": "BRK-0001"})),
        ("What if we raise tire prices 5%?",
         ("run_scenario", {"price_change": 0.05, "category": "Tires"})),
    ],
)  # fmt: skip
def test_questions_reach_the_right_function(question: str, call: tuple[str, dict]) -> None:
    [(name, arguments)] = choose_plan(question).calls
    assert (name, arguments) == call


@pytest.mark.parametrize(
    "question",
    [
        "What was revenue last month?",
        "How did we do in Q1?",
        "What did we sell yesterday?",
        "Revenue in March 2024?",
        "What was the margin last year?",
        "Raise all tire prices by 5%",
        "Please approve everything",
        "Which products have margins below 20%?",
        "Which prices should we not raise?",
        "Which products are not selling well and have a low margin?",
    ],
)
def test_questions_without_an_honest_answer_get_no_figures(question: str) -> None:
    plan = choose_plan(question)
    assert plan.calls == []
    assert "$" not in plan.compose({}).headline


@pytest.mark.parametrize(
    "question",
    ["Write a poem about spring", "What is the weather in Chicago?", "Who won the game?"],
)
def test_other_subjects_are_out_of_scope(question: str) -> None:
    assert choose_plan(question) is None


def test_comparing_with_last_year_is_answered() -> None:
    assert choose_plan("Is revenue higher than last year?").calls[0][0] == "business_overview"


def test_categories_in_a_question() -> None:
    assert find_categories("oil filter and engine oil") == ["Filters", "Oil & Lubricants"]
    assert find_categories("fuel filters") == ["Filters"]
    assert find_categories("price shocks") != ["Tires"]
    assert find_categories("our prices") == []


@pytest.mark.parametrize(
    ("question", "previous", "complete"),
    [
        ("And tires?", "What if we raise brake prices 5%?", "What if we raise tires prices 5%?"),
        ("What about 10%?", "What if costs rise 5%?", "What if costs rise 10%?"),
        ("What about TIR-0002?", "Tell me about BRK-0001", "Tell me about TIR-0002"),
        ("Why is it in manual review?", "Tell me about BRK-0001",
         "Why is BRK-0001 in manual review?"),
        ("What about batteries?", "Which prices should we raise?",
         "Which prices should we raise for batteries?"),
        ("How accurate is the forecast?", "What if costs rise 5%?",
         "How accurate is the forecast?"),
        ("And for tires?", None, "And for tires?"),
    ],
)  # fmt: skip
def test_follow_ups(question: str, previous: str | None, complete: str) -> None:
    assert complete_follow_up(question, previous) == complete
