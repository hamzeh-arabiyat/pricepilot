"""HTTP behavior: contracts, authentication, approvals and error shapes."""

import pytest
from api.main import create_app
from fastapi.testclient import TestClient

from pricepilot.ai.assistant import Assistant, get_assistant
from pricepilot.config import Settings, get_settings
from pricepilot.services.store import get_store

pytestmark = pytest.mark.integration
KEY = {"X-API-Key": "test-key"}


def make_client(store, **overrides) -> TestClient:
    settings = Settings(_env_file=None, ai_enabled=False, **overrides)
    app = create_app()
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_assistant] = lambda: Assistant(store, settings)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(scope="module")
def client(store, models_dir) -> TestClient:
    return make_client(store, api_key="test-key", artifacts_dir=models_dir.parent)


def pending(client: TestClient, **filters) -> list[dict]:
    response = client.get("/recommendations", params={"status": "pending", "limit": 500} | filters)
    return response.json()["items"]


def test_openapi_lists_every_required_endpoint(client) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    required = {
        "get": [
            "/health",
            "/products",
            "/products/{product_id}",
            "/analytics/overview",
            "/analytics/competitors",
            "/analytics/elasticity",
            "/forecasts",
            "/recommendations",
            "/reports/weekly",
        ],
        "post": [
            "/recommendations/generate",
            "/recommendations/{recommendation_id}/approve",
            "/recommendations/{recommendation_id}/reject",
            "/scenarios/simulate",
            "/assistant/query",
        ],
    }
    for method, expected in required.items():
        assert all(method in paths[path] for path in expected)


def test_health(client) -> None:
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["data"] == "synthetic"
    assert body["ai_mode"] == "offline"


def test_product_paging_covers_everything_once(client) -> None:
    seen = []
    for offset in range(0, 80, 25):
        page = client.get("/products", params={"limit": 25, "offset": offset}).json()
        seen += [p["product_id"] for p in page["items"]]
    assert page["total"] == len(seen) == len(set(seen)) == 60


def test_product_filters(client) -> None:
    tires = client.get("/products", params={"category": "Tires"}).json()
    assert tires["total"] > 0
    assert {p["category_name"] for p in tires["items"]} == {"Tires"}
    sku = tires["items"][0]["sku"]
    assert client.get("/products", params={"search": sku.lower()}).json()["total"] == 1
    assert client.get("/products", params={"search": "%' OR 1=1 --"}).json()["total"] == 0


def test_product_detail_and_missing_product(client) -> None:
    body = client.get("/products/1").json()
    assert body["product"]["product_id"] == 1
    assert body["elasticity"]["ci_low"] < body["elasticity"]["ci_high"]
    assert len(body["recent_weeks"]) == 26
    missing = client.get("/products/4040")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_errors_share_one_shape_and_carry_the_request_id(client) -> None:
    response = client.get("/products", params={"limit": 0}, headers={"X-Request-ID": "trace-1"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["request_id"] == response.headers["X-Request-ID"] == "trace-1"
    assert error["details"][0]["field"] == "query.limit"


def test_unsafe_request_id_is_replaced(client) -> None:
    response = client.get("/health", headers={"X-Request-ID": 'x" injected'})
    assert response.headers["X-Request-ID"].isalnum()


def test_analytics_endpoints(client) -> None:
    metrics = client.get("/analytics/overview").json()["metrics"]
    assert metrics["gross_margin_pct"]["value"] == pytest.approx(
        metrics["gross_profit"]["value"] / metrics["revenue"]["value"]
    )
    assert client.get("/analytics/competitors").json()["price_index"]
    low = client.get("/analytics/elasticity", params={"reliability": "low"}).json()
    assert all(item["reliability"] == "low" for item in low["items"])


def test_forecasts_cover_four_weeks_in_each_region(client) -> None:
    body = client.get("/forecasts", params={"product_id": 1}).json()
    assert body["total"] == 16
    assert all(item["forecast_units"] >= 0 for item in body["items"])


WRITES = [
    "/recommendations/generate",
    "/recommendations/1/approve",
    "/recommendations/1/reject",
    "/workflows/competitor-refresh",
    "/workflows/data-quality",
    "/workflows/forecast-refresh",
    "/workflows/competitor-alerts",
    "/workflows/log",
]


@pytest.mark.parametrize("path", WRITES)
def test_writes_need_the_right_key(client, path: str) -> None:
    assert client.post(path, json={}).status_code == 401
    assert client.post(path, json={}, headers={"X-API-Key": "wrong"}).status_code == 401


def test_writes_are_off_when_no_key_is_configured(store) -> None:
    response = make_client(store).post("/recommendations/generate", headers=KEY)
    assert response.status_code == 403


def test_generation_is_idempotent_and_supersedes_old_batches(client) -> None:
    first = client.post("/recommendations/generate", headers=KEY).json()
    assert first["created"] is False  # the fixture already produced this batch
    policy = {"max_increase": 0.05, "max_decrease": 0.05}
    second = client.post("/recommendations/generate", json=policy, headers=KEY).json()
    assert second["created"] is True
    assert second["batch_key"] != first["batch_key"]
    again = client.post("/recommendations/generate", json=policy, headers=KEY).json()
    assert again == second | {"created": False}
    assert all(abs(r["price_change_pct"]) <= 0.0501 for r in pending(client))


def test_invalid_policy_is_rejected(client) -> None:
    for policy in ({"max_increase": 5}, {"objective": "greed"}, {"unknown": 1}):
        response = client.post("/recommendations/generate", json=policy, headers=KEY)
        assert response.status_code == 422


def test_approval_lifecycle(client, store) -> None:
    item = next(r for r in pending(client) if r["action"] in ("increase", "decrease"))
    url = f"/recommendations/{item['recommendation_id']}"
    before = store.load("product_snapshot").set_index("product_id")["list_price"]
    done = client.post(f"{url}/approve", json={"actor": "ana"}, headers=KEY)
    assert done.json()["status"] == "approved"
    assert client.post(f"{url}/reject", json={"actor": "ben"}, headers=KEY).status_code == 409
    history = store.load("recommendation_history")
    entry = history[history["recommendation_id"] == item["recommendation_id"]].iloc[0]
    assert (entry["to_status"], entry["actor"]) == ("approved", "ana")
    after = store.load("product_snapshot").set_index("product_id")["list_price"]
    assert after.equals(before)  # approving never changes a price


def test_manual_review_needs_a_written_reason(client) -> None:
    item = pending(client, action="manual_review")[0]
    url = f"/recommendations/{item['recommendation_id']}/approve"
    assert client.post(url, json={"actor": "ana", "note": " "}, headers=KEY).status_code == 409
    approved = client.post(url, json={"actor": "ana", "note": "Checked cost"}, headers=KEY)
    assert approved.status_code == 200


def test_reject_and_unknown_recommendation(client) -> None:
    item = pending(client)[0]
    url = f"/recommendations/{item['recommendation_id']}/reject"
    assert client.post(url, json={"actor": "ana"}, headers=KEY).json()["status"] == "rejected"
    missing = client.post("/recommendations/999999/approve", json={"actor": "ana"}, headers=KEY)
    assert missing.status_code == 404
    assert client.post(url, json={}, headers=KEY).status_code == 422


def test_scenario_endpoint(client) -> None:
    body = client.post("/scenarios/simulate", json={"cost_change": 0.1}).json()
    assert body["scenario"]["contribution"] < body["baseline"]["contribution"]
    assert body["reoptimized"]["contribution"] >= body["scenario"]["contribution"]
    assert "synthetic" in body["label"]
    unknown = client.post("/scenarios/simulate", json={"category": "Boats"})
    assert unknown.status_code == 404
    assert client.post("/scenarios/simulate", json={"cost_change": 9}).status_code == 422


def test_assistant_and_report_are_labeled_offline(client) -> None:
    answer = client.post("/assistant/query", json={"question": "Why did margin change?"}).json()
    assert answer["mode"] == "offline"
    assert "no AI model" in answer["label"]
    assert answer["sources"] == ["margin_drivers"]
    report = client.get("/reports/weekly").json()
    assert report["mode"] == "offline"
    assert report["answer"]["decisions_needed"]
    assert client.post("/assistant/query", json={"question": "x" * 501}).status_code == 422


def test_live_assistant_requires_the_key(store) -> None:
    client = make_client(store, api_key="test-key")
    settings = Settings(_env_file=None, ai_enabled=True, api_key="test-key")
    client.app.dependency_overrides[get_assistant] = lambda: Assistant(
        store, settings, client=object()
    )
    assert client.post("/assistant/query", json={"question": "Summary"}).status_code == 401
    assert client.get("/reports/weekly").status_code == 401


def test_workflow_endpoints_are_repeatable(client) -> None:
    first = client.post("/workflows/competitor-refresh", headers=KEY).json()
    assert client.post("/workflows/competitor-refresh", headers=KEY).json() == first
    assert client.post("/workflows/data-quality", headers=KEY).json()["passed"] is True
    assert client.post("/workflows/forecast-refresh", headers=KEY).json()["rows"] == 60 * 16
    alerts = client.post("/workflows/competitor-alerts", headers=KEY).json()
    listed = client.get("/workflows/competitor-alerts", params={"needs_review": False}).json()
    assert listed["total"] == alerts["alerts"]


def test_forecast_refresh_without_a_model_explains_itself(store, tmp_path) -> None:
    client = make_client(store, api_key="test-key", artifacts_dir=tmp_path)
    response = client.post("/workflows/forecast-refresh", headers=KEY)
    assert response.status_code == 409
    assert "pricepilot train" in response.json()["error"]["message"]


def test_workflow_log_updates_one_row_per_execution(client, store) -> None:
    body = {"workflow_name": "daily", "execution_key": "daily-1", "status": "running"}
    first = client.post("/workflows/log", json=body, headers=KEY).json()
    done = client.post("/workflows/log", json=body | {"status": "success"}, headers=KEY).json()
    assert first["workflow_run_id"] == done["workflow_run_id"]
    runs = store.load("workflow_runs")
    assert runs[runs["execution_key"] == "daily-1"]["status"].tolist() == ["success"]


def test_oversized_and_unstorable_input_is_refused(client) -> None:
    headers = KEY | {"Content-Type": "application/json"}
    big = client.post("/assistant/query", content=b" " * 1_000_001, headers=headers)
    assert big.status_code == 413
    assert big.json()["error"]["code"] == "too_large"
    unknown_size = client.post("/assistant/query", content=iter([b"{}"]), headers=headers)
    assert unknown_size.status_code == 411

    target = f"/recommendations/{pending(client)[0]['recommendation_id']}/approve"
    nul = client.post(target, json={"actor": "a\x00b"}, headers=KEY)
    nan = client.post(target, content=b'{"actor": "a", "approved_price": NaN}', headers=headers)
    run = b'{"workflow_name":"w","execution_key":"k","status":"success","details":{"x":NaN}}'
    log = client.post("/workflows/log", content=run, headers=headers)
    assert [nul.status_code, nan.status_code, log.status_code] == [422, 422, 422]


def test_bulk_decision_is_all_or_nothing_and_feeds_the_price_file(client) -> None:
    ids = [row["recommendation_id"] for row in pending(client)[:2]]
    body = {"recommendation_ids": ids, "approve": True, "actor": "bulk.tester"}
    broken = body | {"recommendation_ids": [*ids, 99_999_999]}
    assert client.post("/recommendations/decisions", json=body).status_code == 401
    assert client.post("/recommendations/decisions", json=broken, headers=KEY).status_code == 404
    assert {row["recommendation_id"] for row in pending(client)} >= set(ids)

    done = client.post("/recommendations/decisions", json=body, headers=KEY)
    assert [row["status"] for row in done.json()] == ["approved", "approved"]
    prices = client.get("/recommendations/approved")
    assert prices.headers["content-type"].startswith("text/csv")
    listed = {int(line.split(",")[-1]) for line in prices.text.split()[1:]}
    assert listed >= set(ids)
