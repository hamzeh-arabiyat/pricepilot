"""Pricing Intelligence: review, understand and decide on price recommendations."""

from __future__ import annotations

import secrets

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import components as ui
from dashboard.theme import ACTION_COLORS, BLUE, CONTEXT, NAVY, TEAL
from pricepilot.analytics.metrics import recommendation_totals
from pricepilot.config import get_settings
from pricepilot.services.recommendations import InvalidTransitionError, decide
from pricepilot.services.scenarios import price_curve
from pricepilot.services.store import get_store, load_optimizer_inputs

LEVELS = ["high", "medium", "low"]


@st.cache_data(ttl=ui.CACHE_SECONDS)
def _curve(product_id: int) -> pd.DataFrame:
    inputs = load_optimizer_inputs(get_store())
    return price_curve(inputs[inputs["product_id"] == product_id])


def _filters(frame: pd.DataFrame) -> pd.DataFrame:
    columns = st.columns([1.6, 2.8, 1.2, 1.2])
    categories = ui.multiselect_filter(
        columns[0], "Category", sorted(frame["category_name"].unique()), "price_category"
    )
    actions = ui.multiselect_filter(
        columns[1], "Action", list(ui.ACTION_LABELS), "price_action",
        format_func=ui.ACTION_LABELS.get, default=["increase", "decrease", "manual_review"],
    )  # fmt: skip
    risks = ui.multiselect_filter(columns[2], "Risk", LEVELS, "price_risk", format_func=str.title)
    confidence = ui.multiselect_filter(
        columns[3], "Confidence", LEVELS, "price_confidence", format_func=str.title
    )
    return frame[
        frame["category_name"].isin(categories)
        & frame["action"].isin(actions)
        & frame["risk"].isin(risks)
        & frame["confidence"].isin(confidence)
    ]


def _summary(frame: pd.DataFrame, catalogue_units: float) -> None:
    totals = recommendation_totals(frame, catalogue_units)
    columns = st.columns(5)
    ui.kpi(columns[0], "Price increases", f"{totals['increase']:,}")
    ui.kpi(columns[1], "Price decreases", f"{totals['decrease']:,}")
    ui.kpi(
        columns[2],
        "Manual review",
        f"{totals['manual_review']:,}",
        help="The engine will not act alone: the evidence is weak, inputs are poor, or limits "
        "conflict.",
    )
    ui.kpi(
        columns[3],
        "Projected gain",
        ui.signed_dollars(totals["profit_impact"]),
        help="Extra contribution over four weeks from the proposed changes in this selection.",
    )
    ui.kpi(
        columns[4],
        "Effect on total units",
        f"{totals['units_change_pct']:+.1%}",
        help="Effect of the proposed changes in this selection on units across the whole "
        "catalogue. The portfolio floor keeps units within 3% of what usual margins would sell.",
    )


def _scatter(frame: pd.DataFrame) -> None:
    figure = go.Figure()
    for action in ("increase", "decrease", "manual_review"):
        rows = frame[frame["action"] == action]
        figure.add_scatter(
            x=rows["price_change_pct"],
            y=rows["profit_impact"],
            mode="markers",
            name=ui.ACTION_LABELS[action],
            marker={
                "size": 9,
                "color": ACTION_COLORS[action],
                "line": {"color": "white", "width": 1},
                "symbol": "diamond" if action == "manual_review" else "circle",
            },
            customdata=rows[["product_name", "sku", "recommended_price"]],
            hovertemplate="%{customdata[0]} (%{customdata[1]})<br>%{x:+.1%} to "
            "$%{customdata[2]:,.2f}<br>Contribution %{y:$+,.0f}<extra></extra>",
        )
    figure.update_xaxes(tickformat="+.0%", title="Recommended price change")
    figure.update_yaxes(tickformat="$,.0f", title="Projected contribution, 4 weeks")
    st.subheader("Size of change and expected gain")
    ui.show(figure, "impact", "Scatter of price change against projected contribution gain", 340)


def _table(frame: pd.DataFrame) -> int | None:
    columns = [
        "sku", "product_name", "action", "current_price", "recommended_price", "price_change_pct",
        "profit_impact", "probability_of_gain", "risk", "confidence", "elasticity",
        "competitor_avg_price", "category_name", "current_margin_pct", "projected_margin_pct",
        "profit_impact_low", "profit_impact_high", "status",
    ]  # fmt: skip
    money = {"format": "dollar"}
    number = st.column_config.NumberColumn
    event = st.dataframe(
        frame[columns].assign(action=frame["action"].map(ui.ACTION_LABELS)),
        hide_index=True,
        height=380,
        on_select="rerun",
        selection_mode="single-row",
        key="recommendation_table",
        column_config={
            "sku": "SKU",
            "product_name": st.column_config.TextColumn("Product", width="medium"),
            "category_name": "Category",
            "action": "Action",
            "current_price": number("Current", **money),
            "recommended_price": number("Recommended", **money),
            "price_change_pct": number("Change", format="percent"),
            "competitor_avg_price": number("Competitor avg", **money),
            "elasticity": number("Elasticity", format="%.2f"),
            "current_margin_pct": number("Contribution margin now", format="percent"),
            "projected_margin_pct": number("Projected margin", format="percent"),
            "profit_impact": number("Gain, 4 weeks", **money),
            "profit_impact_low": number("Low (5%)", **money),
            "profit_impact_high": number("High (95%)", **money),
            "probability_of_gain": number("Chance of gain", format="percent"),
            "confidence": "Confidence",
            "risk": "Risk",
            "status": "Status",
        },
    )
    rows = event["selection"]["rows"]
    return rows[0] if rows and rows[0] < len(frame) else None


def _curve_chart(row: pd.Series, column: str, title: str, color: str, money: bool) -> go.Figure:
    curve = _curve(int(row["product_id"]))
    supported = curve[curve["supported"]]
    form = "$,.0f" if money else ",.0f"
    figure = go.Figure()
    figure.add_scatter(
        x=[*supported["price"], *supported["price"][::-1]],
        y=[*supported[f"{column}_high"], *supported[f"{column}_low"][::-1]],
        fill="toself",
        fillcolor=color,
        opacity=0.15,
        line={"width": 0},
        hoverinfo="skip",
        name="90% range",
    )
    figure.add_scatter(
        x=curve["price"],
        y=curve[column],
        name="Outside tested prices",
        line={"color": CONTEXT, "width": 2, "dash": "dot"},
        hoverinfo="skip",
    )
    figure.add_scatter(
        x=supported["price"],
        y=supported[column],
        name="Expected",
        line={"color": color, "width": 2.6},
        hovertemplate=f"$%{{x:,.2f}}: %{{y:{form}}}<extra></extra>",
    )
    marks = [(row["current_price"], "Current", "top left")]
    if row["recommended_price"] != row["current_price"]:
        marks.append((row["recommended_price"], "Recommended", "top right"))
    for price, name, position in marks:
        figure.add_vline(
            x=price, line={"color": NAVY, "width": 1.2, "dash": "dash"},
            annotation_text=name, annotation_position=position,
        )  # fmt: skip
    figure.update_xaxes(tickprefix="$", title="List price")
    figure.update_yaxes(tickformat="$~s" if money else ",.0f", title=title, rangemode="tozero")
    return figure


def _detail(row: pd.Series) -> None:
    st.subheader(f"{row['product_name']} ({row['sku']})")
    st.markdown(row["rationale"].replace("$", r"\$"))
    left, right = st.columns(2)
    with left:
        figure = _curve_chart(row, "profit", "Contribution, 4 weeks", TEAL, True)
        ui.show(figure, "profit_curve", "Expected contribution at each price with a 90% range")
    with right:
        figure = _curve_chart(row, "units", "Units, 4 weeks", BLUE, False)
        ui.show(figure, "demand_curve", "Expected units at each price with a 90% range")
    st.caption(
        "Shaded bands show elasticity and forecast uncertainty. The dotted line covers prices more "
        "than 5% outside last year's range, where the model has no evidence. The engine never "
        "recommends those."
    )


def _decision(row: pd.Series) -> None:
    if row["status"] != "pending":
        label = "no action needed" if row["status"] == "no_action" else row["status"]
        st.info(f"Status: {label}.")
        return
    store, key = get_store(), get_settings().api_key
    if store.read_only or key is None:
        st.info(
            "Approvals are switched off in this read-only demo."
            if store.read_only
            else "Set PRICEPILOT_API_KEY to switch on approvals."
        )
        return
    with st.form(f"decision_{row['recommendation_id']}"):
        columns = st.columns([1.2, 1.2, 2.6])
        actor = columns[0].text_input("Your name")
        entered = columns[1].text_input("Access key", type="password")
        note = columns[2].text_input("Note (required for manual-review items)")
        approve, reject, _ = st.columns([1, 1, 5])
        approved = approve.form_submit_button("Approve", type="primary", width="stretch")
        rejected = reject.form_submit_button("Reject", width="stretch")
    if not (approved or rejected):
        return
    if not secrets.compare_digest(entered.encode(), key.get_secret_value().encode()):
        st.error("The access key is not correct.")
    elif len(actor.strip()) < 2:
        st.error("Enter your name. It is kept in the audit trail.")
    else:
        try:
            recommendation_id = int(row["recommendation_id"])
            decide(store.engine, recommendation_id, approved, actor.strip()[:60], note[:500])
        except InvalidTransitionError as exc:
            st.error(f"{exc}.".capitalize())
        else:
            st.cache_data.clear()
            st.toast("Decision recorded. No real price was changed.")
            st.rerun()


def render() -> None:
    """Draw the page."""
    ui.header(
        "Pricing Intelligence",
        "Recommended prices for the next four weeks. A person approves each one, and approving "
        "records a decision without changing any live price.",
    )
    everything = ui.load("recommendations")
    frame = _filters(everything).reset_index(drop=True)
    if frame.empty:
        st.info("No recommendations match these filters.")
        return
    _summary(frame, everything["current_demand"].sum())
    _scatter(frame)
    st.subheader("Recommendations")
    st.caption("Select a row to see its price curve and record a decision.")
    selected = _table(frame)
    ui.download(frame.drop(columns=["binding_constraints"]), "recommendations")
    row = frame.iloc[selected or 0]
    st.divider()
    _detail(row)
    _decision(row)
