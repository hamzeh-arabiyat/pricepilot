"""Every page, the PDF and the workbook with a company's data that lacks rivals and promotions."""

from __future__ import annotations

import io
import sys

import openpyxl
import pytest
import streamlit as st
from sqlalchemy import create_engine, text
from streamlit.testing.v1 import AppTest

from pricepilot.database.connection import migrate
from pricepilot.onboarding.service import Company, import_data
from pricepilot.onboarding.templates import template_workbook
from pricepilot.reporting.pdf import build_executive_report
from pricepilot.reporting.workbook import pricing_workbook
from pricepilot.services import monitoring
from pricepilot.services.recommendations import generate_recommendations
from pricepilot.services.store import PostgresStore, export_snapshot
from pricepilot.services.training import train_models
from tests.company import TODAY, raw

pytestmark = pytest.mark.integration
PAGES = [
    "executive", "pricing", "competitors", "demand", "scenarios", "assistant", "governance",
    "company_data",
]  # fmt: skip


@pytest.fixture(scope="module")
def company_store(database_url: str, tmp_path_factory):
    admin = create_engine(database_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE IF EXISTS company_pages WITH (FORCE)"))
        connection.execute(text("CREATE DATABASE company_pages"))
    engine = create_engine(admin.url.set(database="company_pages"))
    migrate(engine)
    folder = tmp_path_factory.mktemp("company")
    import_data(
        engine, raw(), folder, source="=files", actor="owner", company=Company("Test *Parts*"),
        today=TODAY,
    )  # fmt: skip
    train_models(engine, folder / "models", bootstrap_draws=20)
    generate_recommendations(engine, actor="owner")
    yield PostgresStore(engine)
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE company_pages WITH (FORCE)"))
    admin.dispose()


@pytest.fixture
def active(company_store, monkeypatch):
    from pricepilot.ai.assistant import get_assistant

    monkeypatch.setitem(sys.modules, "__main__", sys.modules["__main__"])
    for module in ("dashboard.components", "dashboard.views.executive", "dashboard.views.pricing",
                   "dashboard.views.scenarios", "dashboard.views.company_data",
                   "pricepilot.ai.assistant"):  # fmt: skip
        __import__(module)
        monkeypatch.setattr(f"{module}.get_store", lambda: company_store)
    get_assistant.cache_clear()
    st.cache_data.clear()
    yield company_store
    get_assistant.cache_clear()
    st.cache_data.clear()


def _page(name: str) -> None:
    import importlib

    importlib.import_module(f"dashboard.views.{name}").render()


@pytest.mark.parametrize("name", PAGES)
def test_page_renders_without_rivals_or_simulation(active, name: str) -> None:
    app = AppTest.from_function(_page, args=(name,), default_timeout=60).run()
    assert not app.exception, [e.message for e in app.exception]
    shown = " ".join(m.value for m in [*app.markdown, *app.caption])
    assert "nan" not in shown.lower().split()
    assert "synthetic" not in shown


def test_report_and_workbook_name_the_company(company_store) -> None:
    assert build_executive_report(company_store).startswith(b"%PDF")
    book = openpyxl.load_workbook(io.BytesIO(pricing_workbook(company_store)))
    assert book["Summary"]["A2"].value.startswith("Company data.")
    assert book["Recommendations"].max_row == 25


def test_company_data_gets_no_invented_rivals_and_is_never_published(
    company_store, tmp_path
) -> None:
    assert monitoring.refresh_competitor_prices(company_store.engine, 1)["skipped"]
    assert company_store.load("feed_coverage").empty
    assert monitoring.check_data_quality(company_store.engine)["passed"]
    assert monitoring.detect_competitor_alerts(company_store.engine)["alerts"] == 0
    with pytest.raises(PermissionError):
        export_snapshot(company_store, tmp_path)


def test_template_can_be_filled_in_and_read_back() -> None:
    from pricepilot.onboarding.readers import read_workbook

    book = openpyxl.load_workbook(io.BytesIO(template_workbook()))
    book["sales"].append(["2026-03-14", "00123", 2, 48.6])
    buffer = io.BytesIO()
    book.save(buffer)
    tables = read_workbook(buffer.getvalue(), "filled.xlsx")
    assert list(tables) == ["sales"]
    assert tables["sales"]["sku"].tolist() == ["00123"]
