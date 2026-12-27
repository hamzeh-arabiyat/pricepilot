"""The research report quotes the saved results, and the dashboard shows the same."""

import json
from pathlib import Path

import pandas as pd
import pytest
from dashboard.views.governance import research_table

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "docs" / "results" / "forecast_v2"
REPORT = (ROOT / "docs" / "forecasting_research.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def results() -> dict:
    return json.loads((RESULTS / "results.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("data", "row"),
    [("m5_items", "| **External test"), ("m5_item_states", "| External, finer"),
     ("uci_test", "| Development data")],
)  # fmt: skip
def test_the_summary_table_matches_the_results(results: dict, data: str, row: str) -> None:
    line = next(text for text in REPORT.splitlines() if text.startswith(row))
    scores, names = results[data]["scores"], results[data]["names"]
    new = scores["new median"]["wape"]
    simple = scores[names["strongest simple"]]["wape"]
    old = scores[names["original system"]]["wape"]
    cells = [cell.strip(" *") for cell in line.split("|")][3:8]
    assert cells[:3] == [f"{old:.1%}", f"{simple:.1%}", f"{new:.1%}"]
    assert cells[3:] == [f"{new / simple - 1:.0%}", f"{new / old - 1:.0%}"]
    assert f"{results[data]['products']:,}" in line


def test_the_external_gain_is_beyond_chance_and_the_baseline_was_the_best(results: dict) -> None:
    for data in ("m5_items", "m5_item_states"):
        gap = results[data]["comparisons"]["new median vs strongest simple"]
        assert gap["high_products"] < 0
        assert gap["high_periods"] < 0
        table = pd.read_csv(RESULTS / f"{data}_test.csv").set_index("forecast")["wape"]
        simple = table[~table.index.str.startswith(("new", "original"))]
        assert simple.idxmin() == results[data]["names"]["strongest simple"]


def test_missed_targets_are_stated(results: dict) -> None:
    score = results["uci_test"]["scores"]["new median"]
    assert score["bias"] < -0.05
    assert f"{-score['bias']:.1%} too low" in REPORT
    assert "borderline, not claimed" in REPORT


def test_published_and_corrected_results_are_both_quoted() -> None:
    table = pd.read_csv(RESULTS / "original_and_corrected.csv").set_index("model")
    row = table.loc["Poisson and seasonal average"]
    quoted = [row[f"{kind}_{part}"] for part in ("validation", "test")
              for kind in ("published", "corrected")]  # fmt: skip
    line = " | ".join(f"**{value:.1%}**" for value in quoted)
    assert line in REPORT


def test_the_dashboard_table(results: dict) -> None:
    table = research_table(results)
    assert len(table) == 8
    external = table[table["data"].str.contains("M5")].set_index("forecast")
    assert external["wape"].idxmin() == "New, median"
