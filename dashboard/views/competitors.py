"""Competitor Intelligence: price position, recent moves and feed quality."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from dashboard import components as ui
from dashboard.theme import BLUE, CONTEXT, DIVERGING


def _heatmap() -> None:
    index = ui.load("competitor_price_index")
    table = index.pivot(index="category_name", columns="competitor_name")
    grid, counts = table["net_price_index"], table["products_compared"]
    grid, counts = grid.iloc[::-1], counts.iloc[::-1]
    spread = max(abs(grid.min().min() - 100), abs(grid.max().max() - 100), 5)
    figure = go.Figure(
        go.Heatmap(
            z=grid.values,
            x=grid.columns,
            y=grid.index,
            customdata=counts.values,
            colorscale=DIVERGING,
            zmin=100 - spread,
            zmax=100 + spread,
            xgap=2,
            ygap=2,
            texttemplate="%{z:.0f}",
            hovertemplate="%{y} against %{x}<br>Index %{z:.1f} over %{customdata} products"
            "<extra></extra>",
            colorbar={"title": "Index", "thickness": 12, "outlinewidth": 0},
        )
    )
    figure.update_xaxes(side="top", showgrid=False)
    figure.update_yaxes(showgrid=False)
    ui.section("Price index by category and competitor", "History")
    ui.show(figure, "index", "Heatmap of our price index against each competitor", 400)
    st.caption(
        "100 means equal prices. Orange means we cost more and teal means we cost less. "
        "Only products that both sellers carry are compared."
    )


def _trend() -> None:
    trend = ui.load("competitor_price_trend")
    ui.section("Price position over time", "History")
    category = st.selectbox("Category", sorted(trend["category_name"].unique()), key="trend_cat")
    rows = trend[trend["category_name"] == category]
    figure = go.Figure(
        go.Scatter(
            x=rows["week_start"],
            y=rows["net_price_index_4w"],
            line={"color": BLUE, "width": 2.4},
            hovertemplate="%{x|%b %d, %Y}: %{y:.1f}<extra></extra>",
        )
    )
    figure.add_hline(
        y=100, line={"color": CONTEXT, "width": 1.4, "dash": "dash"},
        annotation_text="Equal to competitors", annotation_position="bottom right",
    )  # fmt: skip
    figure.update_yaxes(title="Price index")
    ui.show(figure, "trend_chart", f"Price index against competitors for {category}", 300)
    st.caption(
        "Four-week average. Compares our price after promotions with the competitor average for "
        "the same products."
    )


def _moves() -> None:
    alerts = ui.load("competitor_alerts")
    ui.section("Large moves in the latest feed", "History")
    if alerts.empty:
        st.info("No large competitor moves were found.")
        return
    alerts = alerts[alerts["observed_date"] == alerts["observed_date"].max()]
    left, right = st.columns([3, 1], vertical_alignment="bottom")
    chosen = ui.multiselect_filter(
        left, "Competitor", sorted(alerts["competitor_name"].unique()), "move_competitor"
    )
    review_only = right.toggle("Needs review only", value=True)
    rows = alerts[alerts["competitor_name"].isin(chosen)]
    if review_only:
        rows = rows[rows["needs_review"]]
    columns = st.columns(3)
    ui.kpi(columns[0], "Price cuts", f"{int((rows['change_pct'] < 0).sum()):,}")
    ui.kpi(columns[1], "Price increases", f"{int((rows['change_pct'] > 0).sum()):,}")
    ui.kpi(
        columns[2],
        "Estimated weekly revenue effect",
        ui.signed_dollars(rows["estimated_weekly_revenue_impact"].sum()),
        help="Uses the estimated cross-price elasticity. One competitor moves the market average "
        "by only its share of sellers.",
    )
    shown = rows[
        [
            "sku", "product_name", "category_name", "competitor_name", "previous_price",
            "new_price", "change_pct", "estimated_weekly_revenue_impact", "severity",
        ]
    ]  # fmt: skip
    st.dataframe(
        shown,
        hide_index=True,
        height=340,
        column_config={
            "sku": "SKU",
            "product_name": "Product",
            "category_name": "Category",
            "competitor_name": "Competitor",
            "previous_price": st.column_config.NumberColumn("Previous", format="dollar"),
            "new_price": st.column_config.NumberColumn("New", format="dollar"),
            "change_pct": st.column_config.NumberColumn("Change", format="percent"),
            "estimated_weekly_revenue_impact": st.column_config.NumberColumn(
                "Weekly revenue effect", format="dollar"
            ),
            "severity": "Severity",
        },
    )
    ui.download(shown, "competitor_moves")


def _coverage() -> None:
    coverage = ui.load("feed_coverage")
    recent = (
        coverage.sort_values("week_start")
        .groupby("competitor_name")["coverage"]
        .apply(lambda s: s.tail(4).mean())
        .reset_index()
    )
    figure = ui.bars(
        recent,
        "coverage",
        "competitor_name",
        "%{y}: %{x:.0%} of expected prices<extra></extra>",
        "{:.0%}".format,
        color=CONTEXT,
    )
    st.subheader("Feed completeness, last four weeks")
    ui.show(figure, "coverage", "Share of expected competitor prices received", 230)
    st.caption("Missing prices are normal. Pricing pauses when total coverage falls below 60%.")


def render() -> None:
    """Draw the page."""
    index = ui.load("competitor_price_index")
    rivals = index["competitor_name"].nunique()
    note = f"Prices of {rivals} competitors for the products both sides sell."
    if ui.is_synthetic():
        note += " All of them are fictional, and the weekly feed has realistic gaps and errors."
    ui.header("Competitor Intelligence", note)
    if index.empty:
        st.info(
            "No competitor prices have been imported, so prices are set without a competitor "
            "limit. Add a competitor_prices file on the Company Data page."
        )
        return
    _heatmap()
    _moves()
    left, right = st.columns([1.6, 1])
    with left:
        _trend()
    with right:
        _coverage()
