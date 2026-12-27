"""Model Performance and Governance: accuracy, evidence, data quality and audit trail."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import components as ui
from dashboard.theme import BLUE, CONTEXT, TEAL
from pricepilot.forecasting.health import accuracy_by, interval_coverage

TIMESTAMP = "YYYY-MM-DD HH:mm"
RESEARCH = Path(__file__).resolve().parents[2] / "docs/results/forecast_v2/results.json"
FEATURE_LABELS = {
    "mean_4": "Average sales, last 4 weeks",
    "mean_13": "Average sales, last 13 weeks",
    "mean_26": "Average sales, last 26 weeks",
    "national_mean_4": "National sales, last 4 weeks",
    "national_mean_13": "National sales, last 13 weeks",
    "price_vs_recent": "Price against recent average",
    "promo_discount_pct": "Promotion depth",
    "weeks_of_supply": "Stock cover",
    "category_id": "Category",
    "region_id": "Region",
    "brand_tier": "Brand tier",
    "season_sin_1": "Season, spring against autumn",
    "season_cos_1": "Season, winter against summer",
    "season_sin_2": "Half-year cycle, part 1",
    "season_cos_2": "Half-year cycle, part 2",
}


def _forecasts(simulation: dict | None) -> None:
    metrics = ui.latest_metrics("forecast")
    comparison = pd.DataFrame(metrics["comparison"])
    ui.section("Forecast accuracy on held-out weeks", "Forecast")
    left, right = st.container(), st.container()  # stacked: the table needs the full width
    with left:
        figure = go.Figure(
            go.Bar(
                x=comparison["model"].str.replace(" ", "<br>"),
                y=comparison["test_wape_4w"],
                marker={
                    "color": [TEAL if s else CONTEXT for s in comparison["selected"]],
                    "cornerradius": 4,
                },
                text=[f"{v:.1%}" for v in comparison["test_wape_4w"]],
                textposition="outside",
                cliponaxis=False,
                hovertemplate="%{x}: %{y:.1%}<extra></extra>",
            )
        )
        if simulation:
            floor = simulation["forecast_noise_floor"]["four_week_product_wape"]
            figure.add_hline(
                y=floor, line={"color": BLUE, "width": 1.6, "dash": "dash"},
                annotation_text=f"Best<br>possible<br>{floor:.1%}", annotation_x=1.01,
                annotation_xanchor="left", annotation_yanchor="middle",
            )  # fmt: skip
        figure.update_xaxes(showgrid=False)
        figure.update_yaxes(tickformat=".0%", title="Weighted error, 4-week product demand")
        figure.update_layout(margin={"l": 8, "r": 70, "t": 12, "b": 8})
        ui.show(figure, "accuracy", "Weighted forecast error by model", 350)
    with right:
        number = st.column_config.NumberColumn
        columns = ["model", "cv_wape_4w", "test_wape_4w", "test_wape", "test_mae", "test_bias"]
        st.dataframe(
            comparison[columns],
            hide_index=True,
            column_config={
                "model": "Model",
                "cv_wape_4w": number(
                    "Validation error",
                    format="percent",
                    help="Weighted error of four-week product totals over rolling periods. "
                    "Used to choose the model.",
                ),
                "test_wape_4w": number(
                    "Test error", format="percent", help="The same measure on later, unused weeks."
                ),
                "test_wape": number(
                    "Weekly test error", format="percent", help="By week and region."
                ),
                "test_mae": number("Test MAE", format="%.2f"),
                "test_bias": number("Test bias", format="percent"),
            },
        )
        st.caption(
            "The chosen model (teal) is the simplest one within 1% of the best validation error. "
            "The dashed line is the error that randomness alone would cause a perfect model. Only "
            "a simulator can reveal it."
        )
    importance = pd.DataFrame(metrics["importance"]).head(8)
    importance["label"] = (
        importance["feature"]
        .map(FEATURE_LABELS)
        .fillna(importance["feature"].str.replace("_", " ").str.capitalize())
    )
    st.subheader("What drives the forecast")
    figure = ui.bars(
        importance,
        "wape_increase",
        "label",
        "%{y}: error rises %{x:.3f} when shuffled<extra></extra>",
        "{:.3f}".format,
        color=BLUE,
    )
    ui.show(figure, "importance", "Permutation importance of forecast features", 300)
    st.caption("Increase in weighted error when a feature is shuffled. Not a causal effect.")


def _where_it_fails() -> None:
    """Accuracy by product group. An average hides the products a forecast cannot help with."""
    holdout, products = ui.load("forecast_holdout"), ui.load("product_snapshot")
    if holdout.empty:
        return
    ui.section("Where the forecast is weak", "Forecast")
    number = st.column_config.NumberColumn
    shared = {
        "products": number("Products"),
        "units": number("Units sold", format="localized"),
        "wape_4w": number("Error", format="percent", help="Weighted, four-week totals"),
        "bias": number("Bias", format="percent", help="Above zero: forecasts were too high"),
    }
    volume, category = st.columns(2)
    volume.dataframe(
        accuracy_by(holdout, products, "volume"),
        hide_index=True,
        column_config={"volume": "Forecast for four weeks", **shared},
    )
    category.dataframe(
        accuracy_by(holdout, products, "category_name"),
        hide_index=True,
        column_config={"category_name": "Category", **shared},
    )
    coverage = interval_coverage(holdout)["coverage"]
    st.caption(
        f"Unseen weeks. The 90% demand range used for pricing held {coverage['90%']:.0%} of "
        f"four-week totals and the 80% range held {coverage['80%']:.0%}, each checked on products "
        "that did not set the range."
    )


def research_table(results: dict) -> pd.DataFrame:
    """Forecast tests on two public datasets: original, simple and new methods."""
    rows = []
    for key, data in (("uci_test", "UK wholesaler"), ("m5_items", "Walmart M5, external")):
        names, scores = results[key]["names"], results[key]["scores"]
        for label, name in (
            ("Original system", names["original system"]),
            ("Strongest simple method", names["strongest simple"]),
            ("New, median", "new median"),
            ("New, expected demand", "new mean"),
        ):
            score = scores[name]
            rows.append(
                {"data": data, "forecast": label, "wape": score["wape"], "bias": score["bias"]}
            )
    return pd.DataFrame(rows)


def _real_sales() -> None:
    """Research on public data. It is not part of the forecasts used for the prices shown here."""
    if not RESEARCH.exists():
        return
    ui.section("Forecast research on real sales", "History")
    number = st.column_config.NumberColumn
    st.dataframe(
        research_table(json.loads(RESEARCH.read_text(encoding="utf-8"))),
        hide_index=True,
        column_config={
            "data": "Data",
            "forecast": "Forecast",
            "wape": number("Error", format="percent", help="Weighted, four-week product totals"),
            "bias": number("Bias", format="percent", help="Above zero: forecasts were too high"),
        },
    )
    st.caption(
        "The only real data on this page: two public datasets, not the company shown here. "
        "The wholesaler's data was used to develop the new model. The Walmart data was opened "
        "once, after the model was fixed. This is research: the prices in this "
        "dashboard still use the forecast above."
    )


def _specifications() -> None:
    metrics = ui.latest_metrics("elasticity")
    frame, bootstrap = pd.DataFrame(metrics["specifications"]), metrics["supplier_bootstrap"]
    frame["label"] = frame["specification"].str.replace(" (preferred)", "", regex=False)
    colors = [CONTEXT] * (len(frame) - 1) + [TEAL]
    figure = ui.intervals(frame, "elasticity", "ci_low", "ci_high", "label", colors, ".2f")
    figure.update_xaxes(title="Average price elasticity")
    ui.section("Why the elasticity method matters", "Estimate")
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


def _truth(simulation: dict | None) -> None:
    ui.section("Elasticity estimates against the hidden truth", "Simulation")
    if simulation is None:
        st.info("Run `pricepilot evaluate` to score the estimates.")
        return
    scores = simulation["elasticity_scores"]
    columns = st.columns(4)
    ui.kpi(columns[0], "Correlation with truth", f"{scores['correlation']:.2f}")
    ui.kpi(
        columns[1],
        "Typical error (RMSE)",
        f"{scores['rmse_shrunk']:.2f}",
        delta=f"{scores['rmse_shrunk'] - scores['rmse_raw']:+.2f} from blending",
        delta_color="inverse",
    )
    ui.kpi(
        columns[2],
        "95% interval coverage",
        f"{scores['ci95_coverage']:.0%}",
        help="Share of products whose true elasticity falls inside the interval. Ideal is 95%.",
    )
    ui.kpi(columns[3], "Average bias", f"{scores['bias']:+.2f}")
    st.caption(
        "Possible only because the market is simulated. The true values are kept in a separate "
        "file that training and pricing code cannot import, and a test enforces that."
    )


def _quality() -> None:
    left, right = st.columns(2)
    with left:
        st.subheader("Rejected input rows")
        issues = ui.load("data_quality")
        if issues.empty:
            st.info("No rows were rejected.")
        else:
            st.dataframe(
                issues,
                hide_index=True,
                column_config={
                    "table_name": "Table",
                    "rule": "Rule",
                    "rows_rejected": "Rows",
                    "last_detected": st.column_config.DatetimeColumn(
                        "Last seen", format="YYYY-MM-DD"
                    ),
                },
            )
    with right:
        st.subheader("Model runs")
        runs = ui.load("model_runs")[["model_type", "model_name", "trained_through", "created_at"]]
        st.dataframe(
            runs,
            hide_index=True,
            column_config={
                "model_type": "Type",
                "model_name": "Model",
                "trained_through": "Data through",
                "created_at": st.column_config.DatetimeColumn("Run at", format=TIMESTAMP),
            },
        )


def _audit() -> None:
    st.subheader("Approval audit trail")
    history = ui.load("recommendation_history")
    history = history[history["to_status"].isin(["approved", "rejected"])]
    if history.empty:
        st.info("No decisions have been recorded yet.")
    else:
        shown = history[
            ["created_at", "sku", "product_name", "to_status", "current_price",
             "recommended_price", "actor", "note"]
        ]  # fmt: skip
        st.dataframe(shown, hide_index=True)
        ui.download(shown, "audit_trail")
    st.subheader("Automation runs")
    runs = ui.load("workflow_runs")
    if runs.empty:
        st.info("No n8n workflow has reported a run yet.")
    else:
        columns = ["workflow_name", "status", "started_at", "seconds", "execution_key"]
        st.dataframe(runs[columns], hide_index=True)


def _controls() -> None:
    with st.expander("Controls in place"):
        st.markdown(
            """
- **People decide.** Every change needs an approval with a name. Manual-review items also need a
  written reason. No outside pricing system is connected.
- **The audit trail cannot be edited.** A database trigger blocks updates and deletes.
- **Weak evidence stops automation.** Unreliable elasticities, stale competitor prices and
  below-cost items go to a person.
- **Limits always apply.** Price moves are capped at 10%, prices stay near last year's range unless
  cost has risen, and total units stay within 3% of what usual margins would sell.
- **Hidden values stay hidden.** Tests fail the build if model code imports simulator parameters.
            """
        )


def render() -> None:
    """Draw the page."""
    ui.header(
        "Model Performance and Governance",
        "How accurate the models are, where they fail, and the controls around them.",
    )
    simulation = ui.latest_metrics("simulation")
    _forecasts(simulation)
    _where_it_fails()
    if simulation:
        _real_sales()
    _specifications()
    _truth(simulation)
    _controls()
    _quality()
    _audit()
