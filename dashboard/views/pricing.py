"""Pricing Intelligence: review, understand and decide on price recommendations."""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import components as ui
from dashboard.theme import ACTION_COLORS, BLUE, CONTEXT, NAVY, TEAL
from pricepilot.analytics.metrics import EVIDENCE_NOTE, approval_totals, recommendation_totals
from pricepilot.config import get_settings
from pricepilot.optimization import PricingPolicy
from pricepilot.reporting.workbook import approved_price_list, pricing_workbook
from pricepilot.services.recommendations import InvalidTransitionError, decide, decide_many
from pricepilot.services.scenarios import price_curve
from pricepilot.services.store import get_store, load_optimizer_inputs

LEVELS = ["high", "medium", "low"]


@st.cache_data(ttl=ui.CACHE_SECONDS)
def _curve(product_id: int) -> pd.DataFrame:
    inputs = load_optimizer_inputs(get_store())
    return price_curve(inputs[inputs["product_id"] == product_id])


@st.cache_data(ttl=ui.CACHE_SECONDS)
def _workbook() -> bytes:
    return pricing_workbook(get_store())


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
        "catalogue. The volume floor counts products by value, so units can move a little more.",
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
    ui.section("Size of change and expected gain", "Forecast")
    ui.show(figure, "impact", "Scatter of price change against projected contribution gain", 340)


def _table(frame: pd.DataFrame) -> list[int]:
    columns = [
        "sku", "product_name", "action", "current_price", "recommended_price", "price_change_pct",
        "profit_impact", "probability_of_gain", "risk", "confidence", "elasticity",
        "competitor_avg_price", "category_name", "current_margin_pct", "projected_margin_pct",
        "profit_impact_low", "profit_impact_high", "status", "approved_price", "effective_date",
    ]  # fmt: skip
    money = {"format": "dollar"}
    number = st.column_config.NumberColumn
    event = st.dataframe(
        frame[columns].assign(
            action=frame["action"].map(ui.ACTION_LABELS),
            probability_of_gain=frame["probability_of_gain"].clip(upper=0.99),
        ),
        hide_index=True,
        column_order=[
            "sku",
            "product_name",
            "action",
            "current_price",
            "recommended_price",
            "price_change_pct",
            "profit_impact",
            "profit_impact_low",
            "profit_impact_high",
            "probability_of_gain",
            "risk",
        ],
        height=380,
        on_select="rerun",
        selection_mode="multi-row",
        key="recommendation_table",
        column_config={
            "sku": "SKU",
            "product_name": st.column_config.TextColumn("Product", width="medium"),
            "category_name": "Category",
            "action": "Action",
            "current_price": number("Now", **money),
            "recommended_price": number("New", **money),
            "price_change_pct": number("Change", format="percent"),
            "competitor_avg_price": number("Competitor avg", **money),
            "elasticity": number("Elasticity", format="%.2f"),
            "current_margin_pct": number("Contribution margin now", format="percent"),
            "projected_margin_pct": number("Projected margin", format="percent"),
            "profit_impact": number("Gain", help="Contribution over four weeks", **money),
            "profit_impact_low": number("Low", **money),
            "profit_impact_high": number("High", **money),
            "probability_of_gain": number(
                "Chance",
                format="percent",
                help="Modeled chance that contribution rises. 99% is the most that is shown.",
            ),
            "confidence": "Confidence",
            "risk": "Risk",
            "status": "Status",
            "approved_price": number("Approved price", **money),
            "effective_date": st.column_config.DateColumn("From"),
        },
    )
    return [row for row in event["selection"]["rows"] if row < len(frame)]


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
            x=price,
            line={"color": NAVY, "width": 1.2, "dash": "dash"},
            annotation_text=name,
            annotation_position=position,
        )
    figure.update_xaxes(tickprefix="$", title="List price")
    figure.update_yaxes(tickformat="$~s" if money else ",.0f", title=title, rangemode="tozero")
    return figure


def _numbers(row: pd.Series) -> None:
    """Current and projected values side by side."""
    before_units, after_units = row["current_demand"], row["projected_demand"]
    table = pd.DataFrame(
        {
            "": ["List price", "Contribution margin", "Units", "Revenue", "Contribution"],
            "Now": [
                f"${row['current_price']:,.2f}",
                f"{row['current_margin_pct']:.1%}",
                f"{before_units:,.0f}",
                f"${row['current_revenue']:,.0f}",
                f"${row['current_profit']:,.0f}",
            ],
            "Recommended": [
                f"${row['recommended_price']:,.2f}",
                f"{row['projected_margin_pct']:.1%}",
                f"{after_units:,.0f}",
                f"${row['current_revenue'] + row['revenue_impact']:,.0f}",
                f"${row['current_profit'] + row['profit_impact']:,.0f}",
            ],
            "Change": [
                f"{row['price_change_pct']:+.1%}",
                f"{100 * (row['projected_margin_pct'] - row['current_margin_pct']):+.1f} pts",
                f"{after_units / before_units - 1:+.1%}" if before_units else "",
                ui.signed_dollars(row["revenue_impact"]),
                f"{ui.signed_dollars(row['profit_impact'])} "
                f"({ui.signed_dollars(row['profit_impact_low'])} to "
                f"{ui.signed_dollars(row['profit_impact_high'])})",
            ],
        }
    )
    st.dataframe(table, hide_index=True)
    st.caption("Four weeks. The range in brackets covers 90% of the simulated outcomes.")


def _detail(row: pd.Series) -> None:
    st.subheader(f"{row['product_name']} ({row['sku']})")
    st.markdown(ui.plain(row["rationale"]))
    if row["failure_conditions"]:
        st.markdown(f"**When this fails:** {ui.plain(row['failure_conditions'])}")
    _numbers(row)
    left, right = st.columns(2)
    with left:
        figure = _curve_chart(row, "profit", "Contribution, 4 weeks", TEAL, True)
        ui.show(figure, "profit_curve", "Expected contribution at each price with a 90% range")
    with right:
        figure = _curve_chart(row, "units", "Units, 4 weeks", BLUE, False)
        ui.show(figure, "demand_curve", "Expected units at each price with a 90% range")
    st.caption(
        "Shaded bands show elasticity and forecast uncertainty. The dotted line covers prices more "
        "than 5% outside last year's range, where the model has no evidence. The engine goes "
        "there only to pass on a supplier cost increase, and the text above then says so."
    )


def _may_decide() -> bool:
    store = get_store()
    if store.read_only:
        st.info("Approvals are switched off in this read-only demo.")
    elif get_settings().api_key is None:
        st.info("Set PRICEPILOT_API_KEY to switch on approvals.")
    else:
        return True
    return False


def _buttons() -> bool | None:
    """True to approve, False to reject, None when neither was pressed."""
    approve, reject, _ = st.columns([1, 1, 4])
    approved = approve.form_submit_button("Approve", type="primary", width="stretch")
    rejected = reject.form_submit_button("Reject", width="stretch")
    return approved if approved or rejected else None


def _record(action: Callable[[], object]) -> None:
    try:
        action()
    except InvalidTransitionError as exc:
        text = f"{exc}."
        st.error(ui.plain(text[0].upper() + text[1:]))
    else:
        st.cache_data.clear()
        st.toast("Decision recorded. No real price was changed.")
        st.rerun()


def _decision(row: pd.Series) -> None:
    """Decide on one product, if needed at another price."""
    if row["status"] != "pending":
        label = "no action needed" if row["status"] == "no_action" else row["status"]
        if row["status"] == "approved":
            label += f" at ${row['approved_price']:,.2f} from {row['effective_date']}"
        st.info(f"Status: {ui.plain(label)}.")
        return
    if not _may_decide():
        return
    recommendation_id = int(row["recommendation_id"])
    with st.form(f"decision_{recommendation_id}"):
        first, second = st.columns([1, 1, 2]), st.columns(2)
        actor = first[0].text_input("Your name")
        key = first[1].text_input("Access key", type="password")
        note = first[2].text_input("Note (required for manual-review items)", max_chars=500)
        price = second[0].number_input(
            "Price to approve", min_value=0.01, value=float(row["recommended_price"]), step=0.01
        )
        start = second[1].date_input("Starts on", value=row["as_of_date"])
        approved = _buttons()
    if approved is None or not ui.may_write(actor, key):
        return
    _record(
        lambda: decide(
            get_store().engine,
            recommendation_id,
            approved,
            actor.strip()[:60],
            note,
            price if approved else None,
            start if approved else None,
        )
    )


def _bulk_decision(rows: pd.DataFrame) -> None:
    """Decide on several products at their recommended prices."""
    waiting = rows[(rows["status"] == "pending") & (rows["action"] != "manual_review")]
    skipped = len(rows) - len(waiting)
    st.subheader(f"{len(waiting):,} selected recommendations")
    if skipped:
        st.caption(
            f"{skipped:,} more selected rows are not included: they are already decided, need no "
            "change, or need a manual review of their own."
        )
    if waiting.empty or not _may_decide():
        return
    totals = recommendation_totals(waiting)
    st.markdown(
        ui.plain(
            f"Together {ui.signed_dollars(totals['profit_impact'])} of contribution over four "
            f"weeks and {totals['units_change_pct']:+.1%} units on these products."
        )
    )
    with st.form("bulk_decision"):
        columns = st.columns([1, 1, 2])
        actor = columns[0].text_input("Your name")
        key = columns[1].text_input("Access key", type="password")
        note = columns[2].text_input("Note", max_chars=500)
        approved = _buttons()
    if approved is None or not ui.may_write(actor, key):
        return
    ids = [int(i) for i in waiting["recommendation_id"]]
    _record(lambda: decide_many(get_store().engine, ids, approved, actor.strip()[:60], note))


def _approved(everything: pd.DataFrame) -> None:
    """What has been approved so far, whether it keeps volume, and the files to take away."""
    st.divider()
    st.subheader("Approved prices")
    totals = approval_totals(everything)
    left, middle, right = st.columns([2.4, 1, 1], vertical_alignment="center")
    if totals["approved"]:
        left.markdown(
            ui.plain(
                f"{totals['approved']:,} approved, {ui.signed_dollars(totals['profit_impact'])} "
                f"projected contribution over four weeks and {totals['volume_change_pct']:+.1%} "
                "volume across the catalogue."
            )
        )
        floor = PricingPolicy().min_portfolio_volume
        if floor and totals["volume_change_pct"] < floor - 1:
            st.warning(
                "The approved prices together lose more volume than the policy allows. The engine "
                "balances increases with cuts, so review the open decreases as well."
            )
        middle.download_button(
            "Price list (CSV)",
            approved_price_list(get_store()).to_csv(index=False).encode(),
            file_name="approved_prices.csv",
            mime="text/csv",
            icon=":material/download:",
            width="stretch",
        )
    else:
        left.markdown("Nothing has been approved yet.")
    right.download_button(
        "Excel workbook",
        _workbook(),
        file_name="pricepilot_pricing_review.xlsx",
        icon=":material/table:",
        width="stretch",
    )
    st.caption(
        "The workbook holds every recommendation with formulas, a what-if calculator and room for "
        "decisions. Neither file changes a price in any system."
    )


def render() -> None:
    """Draw the page."""
    ui.header(
        "Pricing Intelligence",
        "Recommended prices for the next four weeks. A person approves each one, and approving "
        "records a decision without changing any live price.",
    )
    everything = ui.load("recommendations")
    if everything.empty:
        st.info("There are no recommendations yet. Run `pricepilot optimize`.")
        return
    frame = _filters(everything).reset_index(drop=True)
    if frame.empty:
        st.info("No recommendations match these filters.")
        return
    _summary(frame, everything["current_demand"].sum())
    ui.section("Recommendations", "Forecast")
    st.caption(
        "Select one row to see its price curve and decide. Select several to decide together. "
        + EVIDENCE_NOTE
    )
    selected = _table(frame)
    ui.download(frame.drop(columns=["binding_constraints"]), "recommendations")
    if len(selected) > 1:
        _bulk_decision(frame.iloc[selected])
    else:
        row = frame.iloc[selected[0] if selected else 0]
        _detail(row)
        _decision(row)
    _approved(everything)
    _scatter(frame)
