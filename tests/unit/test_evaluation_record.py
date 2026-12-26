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
    share = own["realised_first_gain"].sum() / own["projected_first_gain"].sum()
    better = (own["net_contribution_change"] > 0) & (own["share_of_runs_better"] >= 0.8)
    assert (len(own), better.sum()) == (6, 1)
    assert "In six unfamiliar test markets" in EVIDENCE_NOTE
    assert "in only one" in EVIDENCE_NOTE
    assert f"about {share:.0%} of its first projected gain" in EVIDENCE_NOTE


def test_the_policy_is_the_one_that_was_tested() -> None:
    """A change to the default policy needs a new test on new markets."""
    from pricepilot.optimization import PricingPolicy

    tested = json.loads((RESULTS / "settings.json").read_text())["policy"]
    assert PricingPolicy().model_dump(mode="json") == pytest.approx(tested)
