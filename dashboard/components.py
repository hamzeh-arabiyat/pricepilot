"""Formatting, cached data access and small building blocks shared by the pages."""

from __future__ import annotations

import secrets
from collections.abc import Callable

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from dashboard.theme import CONTEXT, NAVY, NEGATIVE, POSITIVE
from pricepilot.analytics.metrics import METRIC_DEFINITIONS
from pricepilot.config import get_settings
from pricepilot.onboarding.checks import safe_text
from pricepilot.optimization.explanations import signed_dollars
from pricepilot.services.store import get_store

CACHE_SECONDS = 300
CHART_CONFIG = {"displayModeBar": False}
KINDS = {"History": "gray", "Forecast": "blue", "Estimate": "violet", "Simulation": "orange"}
ACTION_LABELS = {
    "increase": "Increase",
    "decrease": "Decrease",
    "maintain": "Maintain",
    "manual_review": "Manual review",
}


@st.cache_data(ttl=CACHE_SECONDS, show_spinner="Loading data")
def load(name: str) -> pd.DataFrame:
    """Cached dataset from the configured store."""
    return get_store().load(name)


def latest_metrics(model_type: str) -> dict | None:
    """Metrics of the newest model run of a type, or None before the first run."""
    runs = load("model_runs")
    runs = runs[runs["model_type"] == model_type]
    return None if runs.empty else runs.iloc[0]["metrics"]


def is_synthetic() -> bool:
    """Whether the database holds the simulated company."""
    try:
        return load("business_settings")["origin"].iloc[0] == "synthetic" and len(
            load("product_snapshot")
        )
    except SQLAlchemyError:  # a new, empty database
        return False


def plain(text: str) -> str:
    """Escape Markdown that file, model or product text could use for links, images or maths."""
    for character in "\\`*_{}[]()#$!|<>":
        text = text.replace(character, f"\\{character}")
    return text


def may_write(actor: str, key: str) -> bool:
    """Check the name and access key of someone who wants to change data, and explain a refusal."""
    expected = get_settings().api_key
    if expected is None:
        st.error("Set PRICEPILOT_API_KEY to switch on changes.")
    elif not secrets.compare_digest(key.encode(), expected.get_secret_value().encode()):
        st.error("The access key is not correct.")
    elif len(actor.strip()) < 2:
        st.error("Enter your name. It is kept in the audit trail.")
    else:
        return True
    return False


def link(page: str, label: str) -> None:
    """Link to another page of the dashboard, or plain text when a page is shown on its own."""
    pages = st.session_state.get("pages", {})
    if page in pages:
        st.page_link(pages[page], label=label, icon=":material/arrow_forward:")
    else:
        st.markdown(label)


def compact(value: float) -> str:
    """Dollars in thousands or millions, such as $7.27M."""
    size, sign = abs(value), "-" if value < 0 else ""
    if size >= 1e6:
        return f"{sign}${size / 1e6:,.2f}M"
    if size >= 1e4:
        return f"{sign}${size / 1e3:,.0f}K"
    return f"{sign}${size:,.0f}"


def growth(value: float | None) -> str | None:
    """Percentage change with its comparison period."""
    return None if value is None else f"{value:+.1%} vs last year"


def points(value: float | None) -> str | None:
    """Change in a rate, in percentage points."""
    return None if value is None else f"{100 * value:+.1f} pts vs last year"


def header(title: str, note: str) -> None:
    """Page title with a one-line explanation."""
    st.title(title)
    st.markdown(f'<p class="pp-note">{note}</p>', unsafe_allow_html=True)


def section(title: str, kind: str) -> None:
    """Section heading that says what the numbers are: History, Forecast, Estimate, Simulation."""
    st.subheader(f"{title} :{KINDS[kind]}-badge[{kind}]")


def kpi(column: st.delta_generator.DeltaGenerator, label: str, value: str, **options) -> None:
    """Metric card. ``metric`` looks up the tooltip definition."""
    metric = options.pop("metric", None)
    if metric:
        options.setdefault("help", METRIC_DEFINITIONS[metric])
    column.metric(label, value, border=True, **options)


def show(figure: go.Figure, key: str, alt: str, height: int = 320) -> None:
    """Render a chart in the shared style, with alternative text for screen readers."""
    figure.update_layout(template="pricepilot", height=height)
    st.plotly_chart(figure, theme=None, key=key, config=CHART_CONFIG, alt=alt)


def download(frame: pd.DataFrame, name: str, label: str = "Download CSV") -> None:
    """CSV export of exactly the rows on screen. Text can never run as a spreadsheet formula."""
    words = frame.select_dtypes(["object", "string"]).columns
    st.download_button(
        label,
        frame.assign(**{c: frame[c].map(safe_text) for c in words})
        .to_csv(index=False)
        .encode("utf-8"),
        file_name=f"pricepilot_{name}.csv",
        mime="text/csv",
        key=f"csv_{name}",
        icon=":material/download:",
    )


def bars(
    frame: pd.DataFrame, x: str, y: str, hover: str, text: Callable[[float], str], **style
) -> go.Figure:
    """Horizontal bars, largest at the top, with a value label on each."""
    ordered = frame.sort_values(x)
    signed = style.pop("signed", False)
    default = style.pop("color", NAVY)
    colors = [POSITIVE if v >= 0 else NEGATIVE for v in ordered[x]] if signed else default
    figure = go.Figure(
        go.Bar(
            x=ordered[x],
            y=ordered[y],
            orientation="h",
            marker={"color": colors, "cornerradius": 4},
            text=[text(v) for v in ordered[x]],
            textposition="outside",
            cliponaxis=False,
            hovertemplate=hover,
        )
    )
    low, high = min(ordered[x].min(), 0), max(ordered[x].max(), 0)
    pad = 0.2 * (high - low or 1)
    figure.update_xaxes(
        range=[low - (1.3 * pad if low < 0 else 0), high + pad],
        showticklabels=False,
        showgrid=False,
    )
    figure.update_yaxes(showgrid=False)
    return figure


def intervals(
    frame: pd.DataFrame, value: str, low: str, high: str, label: str, colors: list[str], fmt: str
) -> go.Figure:
    """Point estimates with interval whiskers, first row at the top."""
    ordered = frame.iloc[::-1]
    figure = go.Figure(
        go.Scatter(
            x=ordered[value],
            y=ordered[label],
            mode="markers",
            marker={"size": 11, "color": colors[::-1]},
            error_x={
                "type": "data",
                "symmetric": False,
                "array": ordered[high] - ordered[value],
                "arrayminus": ordered[value] - ordered[low],
                "color": CONTEXT,
                "thickness": 2,
                "width": 0,
            },
            customdata=ordered[[low, high]],
            hovertemplate=(
                f"%{{y}}<br>%{{x:{fmt}}} (95% interval %{{customdata[0]:{fmt}}} to "
                f"%{{customdata[1]:{fmt}}})<extra></extra>"
            ),
        )
    )
    figure.update_yaxes(showgrid=False)
    return figure


def waterfall(labels: list[str], values: list[float], measures: list[str], fmt) -> go.Figure:
    """Bridge between two totals."""
    figure = go.Figure(
        go.Waterfall(
            x=labels,
            y=values,
            measure=measures,
            text=[fmt(v) for v in values],
            textposition="outside",
            cliponaxis=False,
            increasing={"marker": {"color": POSITIVE}},
            decreasing={"marker": {"color": NEGATIVE}},
            totals={"marker": {"color": NAVY}},
            connector={"line": {"color": CONTEXT, "width": 1}},
            hovertemplate="%{x}: %{text}<extra></extra>",
        )
    )
    figure.update_xaxes(showgrid=False)
    return figure


def multiselect_filter(
    column: st.delta_generator.DeltaGenerator, label: str, options: list[str], key: str, **extra
) -> list[str]:
    """Multi-select where an empty choice means everything."""
    chosen = column.multiselect(label, options, key=key, placeholder="All", **extra)
    return chosen or options


__all__ = [
    "ACTION_LABELS",
    "bars",
    "compact",
    "download",
    "growth",
    "header",
    "intervals",
    "is_synthetic",
    "kpi",
    "latest_metrics",
    "link",
    "load",
    "may_write",
    "multiselect_filter",
    "plain",
    "points",
    "show",
    "signed_dollars",
    "waterfall",
]
