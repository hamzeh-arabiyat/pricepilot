"""Static checks on the n8n exports: importable shape, no secrets, delivery switched off."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from api.main import create_app
from api.schemas import BatchSummary

FILES = sorted((Path(__file__).parents[2] / "workflows" / "n8n").glob("*.json"))
DELIVERY = {"n8n-nodes-base.slack", "n8n-nodes-base.emailSend"}


@pytest.fixture(params=FILES, ids=lambda p: p.stem)
def workflow(request) -> dict:
    return json.loads(request.param.read_text(encoding="utf-8"))


def _nodes(workflow: dict, suffix: str) -> list[dict]:
    return [n for n in workflow["nodes"] if n["type"].endswith(suffix)]


def test_all_workflows_are_present() -> None:
    assert {p.stem for p in FILES} == {
        "competitor_price_alert",
        "daily_pricing_analysis",
        "error_handler",
        "pricing_approval",
        "weekly_executive_report",
    }


def test_connections_point_to_real_nodes(workflow) -> None:
    names = [n["name"] for n in workflow["nodes"]]
    assert len(names) == len(set(names))
    for source, outputs in workflow["connections"].items():
        assert source in names
        assert all(link["node"] in names for branch in outputs["main"] for link in branch)


def test_delivery_is_off_and_workflow_is_inactive(workflow) -> None:
    assert workflow["active"] is False
    delivery = [n for n in workflow["nodes"] if n["type"] in DELIVERY]
    assert all(n.get("disabled") is True for n in delivery)


def test_no_secret_is_stored(workflow) -> None:
    text = json.dumps(workflow)
    assert not re.search(r"sk-ant-|xox[bap]-|\"password\"|\"apiKey\"", text)


def test_http_calls_use_the_credential_and_an_existing_endpoint(workflow) -> None:
    paths = create_app().openapi()["paths"]
    calls = _nodes(workflow, ".httpRequest")
    assert calls or workflow["name"].endswith("approval")
    for node in calls:
        assert node["credentials"]["httpHeaderAuth"]["name"] == "PricePilot API key"
        path = node["parameters"]["url"].split("api_url }}")[1].split("?")[0]
        if "{{" in path:  # the approval call builds its path from checked input
            assert path == "/recommendations/{{ $json.id }}/{{ $json.decision }}"
            continue
        assert node["parameters"]["method"].lower() in paths[path]


def test_repeatable_calls_retry_and_failures_are_handled(workflow) -> None:
    for node in _nodes(workflow, ".httpRequest"):
        if node["name"] == "Record decision":
            assert node["onError"] == "continueErrorOutput"
        elif node["name"] == "Get weekly report":
            assert "retryOnFail" not in node  # with live AI every attempt costs money
        else:
            assert node["retryOnFail"] is True
    if workflow["id"] != "pricepilot-errors":
        assert workflow["settings"]["errorWorkflow"] == "pricepilot-errors"


def test_a_recorded_decision_is_confirmed_before_it_is_logged() -> None:
    """A failed log entry must not tell the caller that a stored decision failed."""
    path = next(p for p in FILES if p.stem == "pricing_approval")
    links = json.loads(path.read_text("utf-8"))["connections"]
    assert links["Record decision"]["main"][0][0]["node"] == "Reply: recorded"
    assert links["Reply: recorded"]["main"][0][0]["node"] == "Log success"


def test_daily_workflow_reads_fields_the_api_returns() -> None:
    path = next(p for p in FILES if p.stem == "daily_pricing_analysis")
    used = re.findall(
        r"\$\('Generate recommendations'\)\.first\(\)\.json\.(\w+)", path.read_text("utf-8")
    )
    assert used
    assert set(used) <= set(BatchSummary.model_fields)
