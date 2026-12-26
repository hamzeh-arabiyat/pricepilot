"""The published test on unfamiliar markets can be checked by anyone, and is quoted correctly."""

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from pricepilot.analytics.metrics import EVIDENCE_NOTE

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "docs" / "results" / "markets" / "holdout_v4"


def test_the_published_markets_are_the_sealed_ones() -> None:
    fingerprint = hashlib.sha256(
        (ROOT / "evaluation" / "markets" / "holdout.py").read_bytes().replace(b"\r\n", b"\n")
    ).hexdigest()
    protocol = (ROOT / "evaluation" / "PROTOCOL.md").read_text(encoding="utf-8")
    assert fingerprint in protocol
    assert fingerprint == json.loads((RESULTS / "settings.json").read_text())["worlds_sha256"]


def test_the_quoted_share_of_projected_gain_matches_the_record() -> None:
    summary = pd.read_csv(RESULTS / "summary.csv")
    own = summary[summary["contestant"] == "PricePilot"]
    better = (own["net_contribution_change"] > 0) & (own["share_of_runs_better"] >= 0.8)
    assert (len(own), better.sum()) == (6, 1)
    assert "In six unfamiliar test markets" in EVIDENCE_NOTE
    assert "in only one" in EVIDENCE_NOTE


def test_none_of_the_first_projected_gain_appeared() -> None:
    """Projection and result are both taken after $5 for each price change."""
    keys = ["world", "market", "luck"]
    runs = pd.read_csv(RESULTS / "runs.csv")
    own, fixed = (
        runs[runs["contestant"] == name].set_index(keys) for name in ("PricePilot", "Fixed prices")
    )
    first = own["actions"].map(json.loads).str[0]
    changes = first.map(lambda counts: counts.get("increase", 0) + counts.get("decrease", 0))
    gain = own["first_block_contribution"] - fixed["first_block_contribution"] - 5 * changes
    realised = gain.groupby(level="world").mean().sum()
    projected = own["projected_first_gain"].groupby(level="world").mean().sum()
    assert projected == pytest.approx(3_260, abs=1)
    assert realised == pytest.approx(-222, abs=1)
    assert "None of its first projected gain appeared" in EVIDENCE_NOTE


def test_the_single_success_came_from_fewer_price_changes() -> None:
    """The evidence note says so. Without the cost of changes, no market meets the success rule."""
    keys = ["world", "market", "luck"]
    runs = pd.read_csv(RESULTS / "runs.csv")
    managers, own = (
        runs[runs["contestant"] == name].set_index(keys) for name in ("Managers", "PricePilot")
    )
    gain = own["contribution"] / managers["contribution"] - 1
    better = (gain > 0).groupby(level="world").mean()
    success = (gain.groupby(level="world").mean() > 0) & (better >= 0.8)
    assert success.sum() == 0
    changes = own["price_changes"].groupby(level="world").mean()
    assert (changes < managers["price_changes"].groupby(level="world").mean()).all()
    assert "there by making fewer price changes" in EVIDENCE_NOTE


def test_the_policy_is_the_one_that_was_tested() -> None:
    """A change to the default policy needs a new test on new markets."""
    from pricepilot.optimization import PricingPolicy

    tested = json.loads((RESULTS / "settings.json").read_text())["policy"]
    assert PricingPolicy().model_dump(mode="json") == pytest.approx(tested)


def test_the_repeat_with_the_present_engine_equals_the_published_run() -> None:
    """The diagnostic run used engine version 5. Its other contestants must match version 4."""
    keys = ["world", "market", "luck", "contestant"]
    informed = "PricePilot with true elasticities"
    first = pd.read_csv(RESULTS / "runs.csv").set_index(keys).sort_index()
    repeat = pd.read_csv(RESULTS.parent / "holdout_with_truth" / "runs.csv")
    again = repeat[repeat["contestant"] != informed].set_index(keys).sort_index()
    pd.testing.assert_frame_equal(first, again, check_exact=True)

    summary = pd.read_csv(RESULTS.parent / "holdout_with_truth" / "summary.csv")
    known = summary[summary["contestant"] == informed]
    success = (known["net_contribution_change"] > 0) & (known["share_of_runs_better"] >= 0.8)
    assert success.sum() == 4
    assert known["net_contribution_change"].mean() == pytest.approx(0.015, abs=0.0005)
