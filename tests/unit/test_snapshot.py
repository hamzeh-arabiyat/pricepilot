"""The committed extract behind the public demo: complete, honest and read-only."""

import pytest

from pricepilot.ai.assistant import Assistant
from pricepilot.ai.grounding import unsupported_numbers
from pricepilot.ai.offline import choose_plan
from pricepilot.ai.tools import call_tool
from pricepilot.config import Settings
from pricepilot.services.store import SnapshotStore


@pytest.fixture(scope="module")
def snapshot() -> SnapshotStore:
    return SnapshotStore(Settings(_env_file=None).snapshot_dir)


def test_strategy_answer_admits_where_simpler_rules_won(snapshot) -> None:
    question = "Compare the pricing strategies"
    answer = Assistant(snapshot, Settings(_env_file=None, ai_enabled=False)).ask(question).answer
    lost = call_tool(snapshot, "strategy_simulation", {})["simpler_strategy_won"]
    assert lost
    for loss in lost[:3]:
        assert any(loss["winner"] in risk and loss["scenario"] in risk for risk in answer.risks)
    sources = [call_tool(snapshot, name, args) for name, args in choose_plan(question)[0]]
    assert unsupported_numbers(answer.text(), sources) == []


def test_scenario_answer_reports_units_beside_the_gain(snapshot) -> None:
    result = call_tool(snapshot, "run_scenario", {"cost_change": 0.10})
    expected = result["reoptimized"]["units"] / result["scenario"]["units"] - 1
    assert result["units_change_from_repricing_pct"] == pytest.approx(expected, abs=1e-5)
    settings = Settings(_env_file=None, ai_enabled=False)
    answer = Assistant(snapshot, settings).ask("What if supplier costs rise 10%?").answer
    assert f"units by {expected:+.1%}" in answer.summary


def test_ground_truth_is_not_published(snapshot) -> None:
    names = {path.stem for path in snapshot.directory.iterdir()}
    assert not [name for name in names if "truth" in name]
    assert "true_elasticity" not in snapshot.load("elasticities").columns
