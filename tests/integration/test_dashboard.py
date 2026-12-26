"""Every page renders without an exception, on PostgreSQL and on the read-only snapshot."""

from __future__ import annotations

import io
import sys

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from pricepilot.config import get_settings
from pricepilot.optimization.policy import PricingPolicy
from pricepilot.reporting.pdf import _evidence, build_executive_report
from pricepilot.services import store as store_module
from pricepilot.services.recommendations import generate_recommendations
from pricepilot.services.store import SnapshotStore, export_snapshot, latest_run

pytestmark = pytest.mark.integration
PAGES = [
    "executive", "pricing", "competitors", "demand", "scenarios", "assistant", "governance",
]  # fmt: skip


def _page(name: str) -> None:
    import importlib

    importlib.import_module(f"dashboard.views.{name}").render()


@pytest.fixture(autouse=True)
def _restore_main_module(monkeypatch):
    """AppTest replaces ``__main__``, which would break worker processes in later tests."""
    monkeypatch.setitem(sys.modules, "__main__", sys.modules["__main__"])


@pytest.fixture(scope="module")
def snapshot(store, tmp_path_factory):
    folder = tmp_path_factory.mktemp("snapshot")
    export_snapshot(store, folder)
    return SnapshotStore(folder)


@pytest.fixture(params=["postgres", "snapshot"])
def active_store(request, store, snapshot, monkeypatch):
    chosen = store if request.param == "postgres" else snapshot
    for module in ("dashboard.components", "dashboard.views.executive", "dashboard.views.pricing",
                   "dashboard.views.scenarios", "pricepilot.ai.assistant"):  # fmt: skip
        monkeypatch.setattr(f"{module}.get_store", lambda: chosen, raising=False)
    monkeypatch.setattr(store_module, "get_store", lambda: chosen)
    cached_assistant().cache_clear()
    st.cache_data.clear()
    yield chosen
    cached_assistant().cache_clear()
    st.cache_data.clear()


def cached_assistant():
    from pricepilot.ai.assistant import get_assistant

    return get_assistant


def run(name: str) -> AppTest:
    app = AppTest.from_function(_page, args=(name,), default_timeout=60).run()
    assert not app.exception, [e.message for e in app.exception]
    return app


@pytest.mark.parametrize("name", PAGES)
def test_page_renders(active_store, name) -> None:
    app = run(name)
    assert len(app.title) == 1


def test_overview_matches_the_metric_layer(active_store) -> None:
    from pricepilot.analytics.metrics import overview

    app = run("executive")
    margin = next(m for m in app.metric if m.label == "Gross margin")
    expected = overview(active_store)["metrics"]["gross_margin_pct"]["value"]
    assert margin.value == f"{expected:.1%}"


def test_category_filter_limits_the_recommendations(active_store) -> None:
    app = run("pricing")
    frame = active_store.load("recommendations")
    category = frame["category_name"].iloc[0]
    app.multiselect(key="price_category").set_value([category]).run()
    assert not app.exception
    expected = ((frame["category_name"] == category) & (frame["action"] == "increase")).sum()
    assert next(m for m in app.metric if m.label == "Price increases").value == f"{expected:,}"


def test_scenario_preset_moves_the_sliders(active_store) -> None:
    app = run("scenarios")
    app.selectbox(key="preset").set_value("Supplier costs rise 15%").run()
    assert not app.exception
    assert app.session_state["scenario_cost_change"] == 15
    contribution = next(m for m in app.metric if m.label == "Contribution")
    assert contribution.delta.startswith("-")


def test_assistant_answers_and_escapes_markup(active_store) -> None:
    app = run("assistant")
    app.button[0].click().run()
    assert not app.exception
    app.chat_input[0].set_value("[click](http://bad.example) <b>price</b>").run()
    assert not app.exception
    shown = " ".join(m.value for m in app.markdown)
    assert "[click](" not in shown
    assert "<b>price" not in shown


def test_approval_needs_the_access_key(store, trained, monkeypatch) -> None:
    monkeypatch.setenv("PRICEPILOT_API_KEY", "dashboard-test-key")
    get_settings.cache_clear()
    st.cache_data.clear()
    # A slightly different policy makes a new batch in which nothing is decided yet.
    generate_recommendations(trained, PricingPolicy(risk_aversion=0.26), actor="test")
    for module in ("dashboard.components", "dashboard.views.pricing"):
        monkeypatch.setattr(f"{module}.get_store", lambda: store)
    try:
        app = run("pricing")
        app.text_input[0].set_value("Reviewer")
        app.text_input[1].set_value("wrong")
        app.text_input[2].set_value("Looks right")
        app.button[0].click().run()
        assert app.error[0].value == "The access key is not correct."
        app.text_input[1].set_value("dashboard-test-key")
        app.button[0].click().run()
        assert not app.exception
        assert not app.error
        assert (store.load("recommendations")["status"] == "approved").sum() == 1
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        st.cache_data.clear()


def test_demand_page_and_report_quote_the_supplier_interval(active_store) -> None:
    bootstrap = latest_run(active_store, "elasticity")["metrics"]["supplier_bootstrap"]
    interval = f"{bootstrap['ci_low']:.2f} to {bootstrap['ci_high']:.2f}"
    assert any(interval in caption.value for caption in run("demand").caption)
    assert interval in _evidence(active_store)


def test_report_is_a_two_page_pdf(active_store) -> None:
    data = build_executive_report(active_store)
    assert data.startswith(b"%PDF")
    assert data.count(b"/Type /Page\n") == 2
    assert len(io.BytesIO(data).getvalue()) > 5000
