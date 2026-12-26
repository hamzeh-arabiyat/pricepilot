"""Dashboard entry point. Run with ``streamlit run dashboard/app.py``."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:  # Streamlit puts only this folder on the path
    sys.path.insert(0, ROOT)

from dashboard import components as ui  # noqa: E402
from dashboard.theme import CSS  # noqa: E402
from dashboard.views import (  # noqa: E402
    assistant,
    competitors,
    demand,
    executive,
    governance,
    pricing,
    scenarios,
)
from pricepilot.services.store import get_store  # noqa: E402

PAGES = [
    st.Page(executive.render, title="Executive Overview", url_path="overview", default=True),
    st.Page(pricing.render, title="Pricing Intelligence", url_path="pricing"),
    st.Page(competitors.render, title="Competitor Intelligence", url_path="competitors"),
    st.Page(demand.render, title="Demand and Elasticity", url_path="demand"),
    st.Page(scenarios.render, title="Scenario Simulator", url_path="scenarios"),
    st.Page(assistant.render, title="AI Pricing Assistant", url_path="assistant"),
    st.Page(governance.render, title="Model Performance and Governance", url_path="governance"),
]


def main() -> None:
    """Draw the shared frame and the selected page."""
    st.set_page_config(page_title="PricePilot", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    page = st.navigation(PAGES)
    with st.sidebar:
        st.markdown("### PricePilot")
        st.caption("Pricing intelligence for a fictional US parts distributor.")
        st.caption("**All data is synthetic.** No figure describes a real company.")
    try:
        dates = ui.load("business_date").iloc[0]
        ready = ui.latest_metrics("forecast") is not None
    except Exception as exc:  # the first thing a new user sees should be a fix, not a traceback
        st.error("PricePilot has no data to show yet.")
        st.code("pricepilot demo", language="bash")
        st.caption(f"Reason: {type(exc).__name__}")
        st.stop()
    if not ready:
        st.warning("Models are not trained yet. Run `pricepilot train`, then `optimize`.")
        st.stop()
    with st.sidebar:
        st.caption(f"Data through week of {dates['last_week']:%B %d, %Y}")
        if get_store().read_only:
            st.caption("Read-only demo: approvals are switched off.")
    page.run()


main()
