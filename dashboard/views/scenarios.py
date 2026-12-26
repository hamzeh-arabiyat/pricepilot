"""Scenario Simulator: live what-ifs and the strategy comparison."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import components as ui
from dashboard.theme import BLUE, CONTEXT, NAVY, TEAL
from pricepilot.analytics.metrics import strategy_losses
from pricepilot.services.scenarios import ScenarioRequest, simulate_scenario
from pricepilot.services.store import data_origin, get_store, load_optimizer_inputs

PRESETS = {
    "Custom": {},
    "Competitors cut prices 10%": {"competitor_change": -10},
    "Supplier costs rise 15%": {"cost_change": 15},
    "Demand falls 20%": {"demand_change": -20},
    "Peak season, demand up 25%": {"demand_change": 25},
    "Supply disruption, stock down 50%": {"inventory_change": -50},
}
SLIDERS = {
    "price_change": ("Our prices", -20, 20),
    "cost_change": ("Supplier costs", -20, 40),
    "competitor_change": ("Competitor prices", -30, 30),
    "demand_change": ("Market demand", -50, 50),
    "inventory_change": ("Available stock", -90, 100),
}
STRATEGY_ORDER = [
    "PricePilot",
    "One elasticity for all",
    "Cost-plus",
    "Cost-plus and 5% higher",
    "Fixed margin",
    "Rule-based",
    "Competitor matching",
    "Perfect information",
]


@st.cache_data(ttl=ui.CACHE_SECONDS)
def _inputs() -> pd.DataFrame:
    return load_optimizer_inputs(get_store())


def _apply_preset() -> None:
    preset = PRESETS[st.session_state["preset"]]
    for name in SLIDERS:
        st.session_state[f"scenario_{name}"] = preset.get(name, 0)


def _controls() -> ScenarioRequest:
    top = st.columns([2, 2, 1.4])
    top[0].selectbox("Start from", list(PRESETS), key="preset", on_change=_apply_preset)
    names = ["All categories", *sorted(_inputs()["category_name"].unique())]
    category = top[1].selectbox("Category", names)
    margin = top[2].slider("Minimum contribution margin", 0, 40, 8, format="%d%%")
    values = {}
    for column, (name, (label, low, high)) in zip(st.columns(5), SLIDERS.items(), strict=True):
        key = f"scenario_{name}"
        st.session_state.setdefault(key, 0)
        values[name] = column.slider(label, low, high, key=key, format="%+d%%") / 100
    return ScenarioRequest(
        **values,
        min_contribution_margin=margin / 100,
        category=None if category == names[0] else category,
    )


def _whatif() -> None:
    ui.section("What if", "Forecast")
    result = simulate_scenario(_inputs(), _controls(), data_origin(get_store()))
    base, shocked, best = result.baseline, result.scenario, result.reoptimized
    columns = st.columns(4)
    for column, label, name in (
        (columns[0], "Revenue", "revenue"),
        (columns[1], "Contribution", "contribution"),
    ):
        before, after = getattr(base, name), getattr(shocked, name)
        change = f"{after / before - 1:+.1%} vs today" if before else None
        ui.kpi(column, label, ui.compact(after), delta=change)
    change = f"{shocked.units / base.units - 1:+.1%} vs today" if base.units else None
    ui.kpi(columns[2], "Units", f"{shocked.units:,.0f}", delta=change)
    ui.kpi(
        columns[3],
        "Gain from re-optimizing",
        ui.signed_dollars(best.contribution - shocked.contribution),
        help="Extra contribution if the optimizer resets prices under these conditions, "
        "compared with the prices you entered.",
        delta=f"{best.units / shocked.units - 1:+.1%} units" if shocked.units else None,
    )
    labels = ["Today", "Scenario, prices as entered", "Scenario, re-optimized"]
    values = [base.contribution, shocked.contribution, best.contribution]
    figure = go.Figure(
        go.Bar(
            x=labels,
            y=values,
            marker={"color": [CONTEXT, BLUE, TEAL], "cornerradius": 4},
            width=0.45,
            text=[ui.compact(v) for v in values],
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{x}: %{y:$,.0f}<extra></extra>",
        )
    )
    figure.update_xaxes(showgrid=False)
    figure.update_yaxes(tickformat="$~s", title="Contribution, 4 weeks")
    ui.show(figure, "whatif", "Contribution today, under the scenario, and re-optimized", 300)
    if not result.floor_met:
        st.warning(
            "No prices can keep total volume above the limit under these conditions. The "
            "re-optimized bar therefore ignores that limit."
        )
    st.caption(
        f"{result.label}. {result.products:,} products over four weeks. Re-optimizing follows the "
        "same limits as the live recommendations. Holds elasticities fixed and assumes "
        "competitors do not respond."
    )


def _strategies() -> None:
    st.divider()
    ui.section("How PricePilot compares with other pricing strategies", "Simulation")
    metrics = ui.latest_metrics("simulation")
    if metrics is None:
        st.info("Run `pricepilot evaluate` to simulate the strategies.")
        return
    summary = pd.DataFrame(metrics["strategy_summary"])
    names = summary["scenario"].unique().tolist()
    scenario = st.selectbox("Market condition or stress test", names)
    rows = summary[summary["scenario"] == scenario].set_index("strategy").loc[STRATEGY_ORDER]
    rows = rows.reset_index()
    colors = [TEAL, *[BLUE] * (len(STRATEGY_ORDER) - 2), CONTEXT]
    figure = ui.intervals(
        rows, "contribution_change_pct", "ci_low", "ci_high", "strategy", colors, "+.1%"
    )
    figure.add_vline(x=0, line={"color": NAVY, "width": 1.2})
    figure.update_xaxes(tickformat="+.0%", title="Contribution against existing pricing")
    ui.show(figure, "strategies", "Contribution change by pricing strategy with intervals", 340)
    columns = [
        "strategy", "contribution_change_pct", "revenue_change_pct", "units_change_pct",
        "gross_margin_pct", "stockout_rate", "price_changes", "worst_seed",
    ]  # fmt: skip
    percent = st.column_config.NumberColumn
    st.dataframe(
        summary[summary["scenario"] == scenario][columns].round({"price_changes": 0}),
        hide_index=True,
        column_config={
            "strategy": "Strategy",
            "contribution_change_pct": percent("Contribution", format="percent"),
            "revenue_change_pct": percent("Revenue", format="percent"),
            "units_change_pct": percent("Units", format="percent"),
            "gross_margin_pct": percent("Gross margin", format="percent"),
            "stockout_rate": percent("Stockouts", format="percent"),
            "price_changes": percent("Price changes", format="localized", help="Over 24 weeks"),
            "worst_seed": percent("Worst run", format="percent"),
        },
    )
    ui.download(summary, "strategy_simulation", "Download all scenarios")
    seeds = int(rows["seeds"].iloc[0])
    st.caption(
        f"24 simulated weeks, averaged over {seeds} random demand paths shared by every strategy. "
        "Whiskers are 95% intervals for simulation noise only. 'Perfect information' is the "
        "same engine given the true demand model, which no real company has. 'Existing pricing' "
        "is management's own rule, which keeps reacting to costs, rivals and demand."
    )

    losses = strategy_losses(summary)
    if len(losses):
        ui.section("Where a simpler strategy did better", "Simulation")
        st.dataframe(
            losses,
            hide_index=True,
            column_config={
                "scenario": "Condition",
                "winner": "Best simple strategy",
                "winner_contribution": percent("Its contribution", format="percent"),
                "winner_units": percent("Its units", format="percent"),
                "own_contribution": percent("PricePilot contribution", format="percent"),
                "own_units": percent("PricePilot units", format="percent"),
            },
        )
        st.caption(
            "Raising every price 5% earns more in the simulator because its customers never leave "
            "for good, and it costs about a tenth of all units. "
            "PricePilot sends uncertain products to a person and keeps their old price until "
            "someone decides. In a sudden cost jump that delay costs more than the optimizer "
            "earns, so clear the review queue first."
        )

    own = summary[summary["strategy"] == "PricePilot"].reset_index(drop=True)
    ui.section("PricePilot under every condition tested", "Simulation")
    figure = ui.intervals(
        own, "contribution_change_pct", "ci_low", "ci_high", "scenario", [TEAL] * len(own), "+.1%"
    )
    figure.add_vline(x=0, line={"color": NAVY, "width": 1.2})
    figure.update_xaxes(tickformat="+.0%", title="Contribution against existing pricing")
    ui.show(figure, "robustness", "PricePilot contribution change under each scenario", 470)
    st.caption(
        "The last eight rows break an assumption or change the policy. Results depend most on "
        "getting elasticity right, and on how much volume management is willing to lose."
    )


def render() -> None:
    """Draw the page."""
    ui.header(
        "Scenario Simulator",
        "Test a market change against current prices, then see how pricing strategies held up in "
        "simulation.",
    )
    _whatif()
    if ui.is_synthetic():  # strategies can only be compared where the true demand is known
        _strategies()
