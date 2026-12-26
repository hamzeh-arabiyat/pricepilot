"""Executive Overview: how the business is doing and what needs a decision."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import components as ui
from dashboard.theme import BLUE, CONTEXT, TEAL
from pricepilot.analytics.metrics import overview, recommendation_totals
from pricepilot.analytics.segmentation import segment_products, segment_summary
from pricepilot.reporting.pdf import build_executive_report
from pricepilot.services.store import get_store


@st.cache_data(ttl=ui.CACHE_SECONDS)
def _report() -> bytes:
    return build_executive_report(get_store())


def _kpis() -> None:
    metrics = overview(get_store())["metrics"]
    totals = recommendation_totals(ui.load("recommendations"))
    first, second = st.columns(4), st.columns(4)
    for column, label, name in (
        (first[0], "Revenue", "revenue"),
        (first[1], "Contribution", "contribution"),
        (first[2], "Gross profit", "gross_profit"),
    ):
        value = metrics[name]
        change = ui.growth(value["vs_prior_year"])
        ui.kpi(column, label, ui.compact(value["value"]), delta=change, metric=name)
    margin = metrics["gross_margin_pct"]
    ui.kpi(
        first[3],
        "Gross margin",
        f"{margin['value']:.1%}",
        delta=ui.points(margin["vs_prior_year"]),
        metric="gross_margin_pct",
    )
    units = metrics["units"]
    change = ui.growth(units["vs_prior_year"])
    ui.kpi(second[0], "Units sold", f"{units['value']:,.0f}", delta=change)
    price = metrics["price_realization"]
    ui.kpi(
        second[1],
        "Price realization",
        f"{price['value']:.1%}",
        delta=ui.points(price["vs_prior_year"]),
        metric="price_realization",
    )
    stockouts = metrics["stockout_rate"]
    ui.kpi(
        second[2],
        "Stockout rate",
        f"{stockouts['value']:.1%}",
        delta=ui.points(stockouts["vs_prior_year"]),
        delta_color="inverse",
        metric="stockout_rate",
    )
    ui.kpi(
        second[3],
        "Projected gain, next 4 weeks",
        ui.signed_dollars(totals["profit_impact"]),
        help="Model estimate of extra contribution if every proposed price change is approved. "
        "Manual-review items are excluded.",
    )


def _attention() -> None:
    totals = recommendation_totals(ui.load("recommendations"))
    alerts = ui.load("competitor_alerts")
    health = ui.load("inventory_health")["inventory_status"].value_counts()
    gaps = len(ui.load("cost_passthrough_gaps"))
    st.subheader("Needs attention")
    rows = [
        (totals["pending"], "price recommendations waiting for a decision", "Pricing Intelligence"),
        (int(alerts["needs_review"].sum()), "competitor moves to check", "Competitor Intelligence"),
        (int(health.get("At risk", 0)), "products likely to run out", "Inventory"),
        (gaps, "products whose cost rose faster than their price", "Margin"),
    ]
    for count, text, area in rows:
        st.markdown(f"**{count:,}** {text} &nbsp;<span class='pp-tag'>{area}</span>",
                    unsafe_allow_html=True)  # fmt: skip


def _trend() -> None:
    weekly = ui.load("weekly_kpis")
    figure = go.Figure()
    for column, name, color in (
        ("revenue_4w_avg", "Revenue", BLUE),
        ("gross_profit_4w_avg", "Gross profit", TEAL),
    ):
        figure.add_scatter(
            x=weekly["week_start"],
            y=weekly[column],
            name=name,
            line={"color": color, "width": 2.4},
            hovertemplate="%{y:$,.0f}",
        )
    figure.update_layout(hovermode="x unified")
    figure.update_yaxes(tickformat="$~s", rangemode="tozero")
    st.subheader("Weekly revenue and gross profit")
    ui.show(figure, "trend", "Line chart of weekly revenue and gross profit, four-week average")
    st.caption("Four-week moving average.")


def _bridges() -> None:
    left, right = st.columns(2)
    with left:
        pvm = ui.load("price_volume_mix").drop(columns="category_name").sum()
        labels = ["Last year", "Price", "Volume", "Mix", "New", "Dropped", "This year"]
        values = [
            pvm["revenue_prior"],
            pvm["price_effect"],
            pvm["volume_effect"],
            pvm["mix_effect"],
            pvm["new_product_effect"],
            pvm["discontinued_effect"],
            pvm["revenue_current"],
        ]
        measures = ["absolute", *["relative"] * 5, "total"]
        st.subheader("Why revenue changed against last year")
        figure = ui.waterfall(labels, values, measures, ui.compact)
        low = 0.85 * min(pvm["revenue_prior"], pvm["revenue_current"])
        top = 1.04 * (pvm["revenue_prior"] + max(pvm["price_effect"], 0))
        figure.update_yaxes(tickformat="$~s", range=[low, top])
        ui.show(figure, "pvm", "Waterfall of price, volume and mix effects on revenue")
        st.caption("Last 13 weeks against the same weeks a year earlier. Axis does not start at 0.")
    with right:
        bridge = ui.load("margin_bridge")
        effects = bridge[["price_effect_pp", "cost_effect_pp", "mix_effect_pp"]].sum()
        frame = pd.DataFrame({"driver": ["Price", "Product cost", "Mix"], "points": effects.values})
        before, after = bridge[["total_margin_prior_pct", "total_margin_current_pct"]].iloc[0]
        st.subheader("Why gross margin changed in the last four weeks")
        figure = ui.bars(
            frame,
            "points",
            "driver",
            "%{y}: %{x:+.2f} points<extra></extra>",
            lambda v: f"{v:+.2f} pts",
            signed=True,
        )
        ui.show(figure, "margin", "Bars of price, cost and mix effects on gross margin")
        st.caption(
            f"Gross margin moved from {before:.1%} to {after:.1%} against the four weeks before."
        )


def _categories() -> None:
    frame = ui.load("category_profitability")
    left, right = st.columns([1, 1.25])
    with left:
        st.subheader("Contribution by category")
        figure = ui.bars(
            frame,
            "contribution",
            "category_name",
            "%{y}: %{x:$,.0f}<extra></extra>",
            ui.compact,
            color=BLUE,
        )
        ui.show(figure, "categories", "Bars of contribution by product category", 390)
    with right:
        st.subheader("Category detail, last 13 weeks")
        table = frame[
            ["category_name", "revenue", "revenue_yoy", "contribution", "gross_margin_pct"]
        ]
        percent = st.column_config.NumberColumn(format="percent")
        st.dataframe(
            table,
            hide_index=True,
            height=390,
            column_config={
                "category_name": "Category",
                "revenue": st.column_config.NumberColumn("Revenue", format="dollar"),
                "contribution": st.column_config.NumberColumn("Contribution", format="dollar"),
                "gross_margin_pct": percent | {"label": "Gross margin"},
                "revenue_yoy": percent | {"label": "Revenue growth"},
            },
        )
        ui.download(frame, "categories")


def _segments() -> None:
    segments = segment_products(get_store())
    summary = segment_summary(segments)
    st.subheader("Product segments")
    st.markdown(
        '<p class="pp-note">Each product is rated on margin, volume and price sensitivity. The '
        "segment suggests where to look first. The optimizer sets the price.</p>",
        unsafe_allow_html=True,
    )
    st.dataframe(
        summary,
        hide_index=True,
        column_config={
            "segment": "Segment",
            "posture": st.column_config.TextColumn("Default pricing posture", width="large"),
            "products": "Products",
            "revenue": st.column_config.NumberColumn("Revenue", format="dollar"),
            "contribution": st.column_config.NumberColumn("Contribution", format="dollar"),
            "median_elasticity": st.column_config.NumberColumn("Median elasticity", format="%.2f"),
        },
    )
    ui.download(segments, "segments", "Download product segments")


def _abc() -> None:
    abc = ui.load("abc_analysis").sort_values("cumulative_share")
    share = (abc.reset_index(drop=True).index + 1) / len(abc)
    figure = go.Figure(
        go.Scatter(
            x=share,
            y=abc["cumulative_share"],
            line={"color": BLUE, "width": 2.4},
            hovertemplate="Top %{x:.0%} of products make %{y:.0%} of revenue<extra></extra>",
        )
    )
    for level, name in ((0.8, "A"), (0.95, "B")):
        figure.add_hline(
            y=level, line={"color": CONTEXT, "width": 1, "dash": "dot"},
            annotation_text=f"Class {name} up to {level:.0%}", annotation_position="bottom right",
        )  # fmt: skip
    figure.update_xaxes(tickformat=".0%", title="Share of products", range=[0, 1])
    figure.update_yaxes(tickformat=".0%", title="Share of revenue", range=[0, 1.02])
    counts = abc["abc_class"].value_counts()
    st.subheader("Revenue concentration (ABC analysis)")
    ui.show(figure, "abc", "Cumulative revenue share by share of products")
    st.caption(
        f"{counts['A']} products are class A (first 80% of revenue), {counts['B']} class B and "
        f"{counts['C']} class C."
    )


def _regions() -> None:
    st.subheader("Regions")
    st.dataframe(
        ui.load("regional_performance").drop(columns="contribution"),
        hide_index=True,
        column_config={
            "region_name": "Region",
            "revenue": st.column_config.NumberColumn("Revenue", format="dollar"),
            "gross_margin_pct": st.column_config.NumberColumn("Gross margin", format="percent"),
            "revenue_yoy": st.column_config.NumberColumn("Revenue growth", format="percent"),
            "stockout_rate": st.column_config.NumberColumn("Stockout rate", format="percent"),
        },
    )
    lost = ui.load("stockout_cost")
    st.markdown(
        f"Stockouts cost an estimated **{ui.compact(lost['estimated_lost_contribution'].sum())}** "
        "of contribution over the past year. This compares each product's sales while out of stock "
        "with its own normal rate."
    )


def render() -> None:
    """Draw the page."""
    top, action = st.columns([4, 1], vertical_alignment="bottom")
    with top:
        ui.header("Executive Overview", "Last 13 weeks against the same quarter last year.")
    action.download_button(
        "Executive PDF",
        _report(),
        file_name="pricepilot_executive_report.pdf",
        mime="application/pdf",
        icon=":material/description:",
        width="stretch",
    )
    _kpis()
    left, right = st.columns([2, 1])
    with left:
        _trend()
    with right:
        _attention()
    _bridges()
    _categories()
    _segments()
    left, right = st.columns(2)
    with left:
        _abc()
    with right:
        _regions()
