"""Demand and Elasticity: forecasts, price sensitivity and how far to trust them."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import components as ui
from dashboard.theme import AMBER, BLUE, CONTEXT, TEAL

RELIABILITY = {"high": TEAL, "medium": BLUE, "low": AMBER}


def _product_forecast() -> None:
    st.subheader("Product demand and forecast")
    snapshot = ui.load("product_snapshot").sort_values("revenue_13w", ascending=False)
    labels = (snapshot["product_name"] + " (" + snapshot["sku"] + ")").tolist()
    chosen = st.selectbox("Product, by recent revenue", labels, key="forecast_product")
    product = snapshot.iloc[labels.index(chosen)]
    history = ui.load("product_week")
    history = history[history["product_id"] == product["product_id"]].tail(52)
    holdout = ui.load("forecast_holdout")
    holdout = holdout[holdout["product_id"] == product["product_id"]]
    future = ui.load("forecast_next")
    future = future[future["product_id"] == product["product_id"]]
    future = future.groupby("week_start", as_index=False)["forecast_units"].sum()

    figure = go.Figure()
    figure.add_scatter(
        x=history["week_start"], y=history["units"], name="Units sold",
        line={"color": CONTEXT, "width": 2}, hovertemplate="%{y:,.0f}",
    )  # fmt: skip
    figure.add_scatter(
        x=holdout["week_start"], y=holdout["forecast_units"], name="Forecast on held-out weeks",
        line={"color": BLUE, "width": 2.4}, hovertemplate="%{y:,.0f}",
    )  # fmt: skip
    figure.add_scatter(
        x=future["week_start"], y=future["forecast_units"], name="Next four weeks",
        line={"color": TEAL, "width": 2.4, "dash": "dash"}, mode="lines+markers",
        hovertemplate="%{y:,.0f}",
    )  # fmt: skip
    stockouts = history[history["stockout_regions"] > 0]
    figure.add_scatter(
        x=stockouts["week_start"], y=stockouts["units"], name="Out of stock in a region",
        mode="markers", marker={"color": AMBER, "size": 8, "symbol": "x"}, hoverinfo="skip",
    )  # fmt: skip
    figure.update_layout(hovermode="x unified")
    figure.update_yaxes(title="Units a week, all regions", rangemode="tozero")
    ui.show(figure, "forecast", f"Weekly units and forecasts for {chosen}", 340)
    st.caption(
        "Held-out weeks were never used for training or model choice. They sum the regions that "
        "had stock, so they can sit below total sales. Forecasts assume today's price."
    )


def _category_elasticity() -> None:
    metrics = ui.latest_metrics("elasticity")
    names = ui.load("product_snapshot")[["category_id", "category_name"]].drop_duplicates()
    frame = pd.DataFrame(metrics["categories"]).merge(names, on="category_id")
    frame = frame.sort_values("elasticity").reset_index(drop=True)
    figure = ui.intervals(
        frame, "elasticity", "ci_low", "ci_high", "category_name", [BLUE] * len(frame), ".2f"
    )
    figure.update_xaxes(title="Price elasticity (further left means more price sensitive)")
    st.subheader("Price sensitivity by category")
    ui.show(figure, "category_elasticity", "Category elasticities with 95% intervals", 360)
    st.caption(
        "A value of -2.5 means a 1% price increase lowers units by about 2.5%. Category intervals "
        "treat products as independent, so they are somewhat too narrow."
    )


def _specifications() -> None:
    metrics = ui.latest_metrics("elasticity")
    frame, bootstrap = pd.DataFrame(metrics["specifications"]), metrics["supplier_bootstrap"]
    frame["label"] = frame["specification"].str.replace(" (preferred)", "", regex=False)
    colors = [CONTEXT] * (len(frame) - 1) + [TEAL]
    figure = ui.intervals(frame, "elasticity", "ci_low", "ci_high", "label", colors, ".2f")
    figure.update_xaxes(title="Average price elasticity")
    st.subheader("Why the method matters")
    ui.show(figure, "specifications", "Average elasticity under four model specifications", 360)
    st.caption(
        "The same data gives very different answers. Simple regression understates price "
        "sensitivity because managers raise prices when demand is strong. The preferred model "
        "uses supplier cost changes to separate the two. "
        f"Its average is {frame['elasticity'].iloc[-1]:.2f}, with a 95% interval of "
        f"{bootstrap['ci_low']:.2f} to {bootstrap['ci_high']:.2f}. That interval comes from "
        f"resampling the {bootstrap['suppliers']} suppliers, because their cost changes hit many "
        "products at once. The other three treat products as independent."
    )


def _products() -> None:
    frame = ui.load("elasticities")
    st.subheader("Product estimates")
    counts = frame["reliability"].value_counts()
    columns = st.columns(3)
    for column, level, meaning in zip(
        columns,
        RELIABILITY,
        (
            "Enough price movement and sales to rely on the product's own estimate.",
            "The product's data and its category average are blended.",
            "Too little evidence. The category average is used and any change goes to a person.",
        ),
        strict=True,
    ):
        ui.kpi(column, f"{level.title()} reliability", f"{counts.get(level, 0):,}", help=meaning)

    left, right = st.container(), st.container()  # stacked: the table needs the full width
    with left:
        figure = go.Figure()
        for level, color in RELIABILITY.items():
            rows = frame[frame["reliability"] == level]
            figure.add_histogram(
                x=rows["elasticity"], name=level.title(), marker={"color": color},
                xbins={"size": 0.2}, hovertemplate="%{y} products near %{x}<extra></extra>",
            )  # fmt: skip
        figure.update_layout(barmode="stack", bargap=0.06)
        figure.update_xaxes(title="Elasticity")
        figure.update_yaxes(title="Products")
        ui.show(figure, "distribution", "Histogram of product elasticities by reliability", 280)
    with right:
        chosen = st.multiselect(
            "Category", sorted(frame["category_name"].unique()), placeholder="All", key="el_cat"
        )
        rows = frame[frame["category_name"].isin(chosen)] if chosen else frame
        number = st.column_config.NumberColumn
        shown = rows[
            [
                "sku", "product_name", "category_name", "elasticity", "ci_low", "ci_high",
                "raw_elasticity", "weight_on_product", "reliability", "source",
            ]
        ]  # fmt: skip
        st.dataframe(
            shown,
            hide_index=True,
            height=285,
            column_config={
                "sku": "SKU",
                "product_name": "Product",
                "category_name": "Category",
                "elasticity": number("Elasticity", format="%.2f"),
                "ci_low": number("95% low", format="%.2f"),
                "ci_high": number("95% high", format="%.2f"),
                "raw_elasticity": number(
                    "Before blending", format="%.2f", help="Estimate from this product alone."
                ),
                "weight_on_product": number(
                    "Own-data weight",
                    format="percent",
                    help="How much the blended estimate relies on the product's own data.",
                ),
                "reliability": "Reliability",
                "source": "Source",
            },
        )
        ui.download(shown, "elasticities")


def render() -> None:
    """Draw the page."""
    ui.header(
        "Demand and Elasticity",
        "What we expect to sell at today's prices, and how demand should respond if prices change.",
    )
    _product_forecast()
    left, right = st.columns(2)
    with left:
        _category_elasticity()
    with right:
        _specifications()
    _products()
    with st.expander("How to read these estimates"):
        st.markdown(
            """
- **Forecast and elasticity answer different questions.** The forecast predicts sales at the
  current price. The elasticity predicts how sales change when we change the price.
- **Association is not cause.** The preferred model is causal only if supplier cost changes affect
  sales through price alone. That is true in this simulator and must be argued for in real data.
- **Stockout weeks are left out.** Sales were limited by stock then, not by demand.
- **Short-run effects only.** Weekly data shows the response over weeks. It says nothing about
  customers lost over years.
            """
        )
