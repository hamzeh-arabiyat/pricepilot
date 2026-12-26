"""Estimation, forecasting and simulation on a small market with known truth."""

import json

import numpy as np
import pandas as pd
import pytest

from pricepilot.econometrics.bootstrap import supplier_bootstrap
from pricepilot.econometrics.elasticity import estimate_elasticities, fit_average_elasticity
from pricepilot.forecasting.features import (
    FEATURES,
    HORIZON,
    LAGGED_FEATURES,
    as_forecast,
    build_features,
)
from pricepilot.forecasting.health import recent_accuracy
from pricepilot.forecasting.training import (
    TEST_WEEKS,
    forecast_metrics,
    forecast_next_weeks,
    load_model,
    select_model,
)
from pricepilot.services.store import PostgresStore, latest_run
from pricepilot.services.training import refresh_forecasts
from pricepilot.simulation.backtest import (
    SCENARIOS,
    build_environment,
    run_backtest,
    summarize_backtest,
)
from pricepilot.simulation.evaluation import score_elasticities, score_specifications

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def estimates(panel):
    return estimate_elasticities(panel)


def test_instrumented_estimate_is_closer_to_truth_than_naive(estimates, market) -> None:
    scored = score_specifications(estimates.specifications, market)
    error = scored["bias"].abs().tolist()
    assert error[-1] < 0.35 * error[0]
    assert scored["ci_low"].iloc[-1] <= scored["true_elasticity"].iloc[-1]


def test_supplier_bootstrap_is_repeatable_and_surrounds_the_estimate(panel) -> None:
    alone = supplier_bootstrap(panel, draws=8)
    shared = supplier_bootstrap(panel, draws=8, workers=2)
    assert shared == pytest.approx(alone)
    assert alone["suppliers"] == panel["supplier_id"].nunique()
    assert alone["ci_low"] < fit_average_elasticity(panel) < alone["ci_high"]


def test_training_quotes_the_supplier_interval_and_keeps_the_estimate(store, estimates) -> None:
    metrics = latest_run(store, "elasticity")["metrics"]
    stored, bootstrap = metrics["specifications"], metrics["supplier_bootstrap"]
    for column in ("std_error", "ci_low", "ci_high"):
        assert stored[-1][column] == bootstrap[column]
    original = estimates.specifications
    assert [row["elasticity"] for row in stored] == pytest.approx(original["elasticity"].tolist())
    assert [row["ci_low"] for row in stored[:-1]] == pytest.approx(original["ci_low"][:-1].tolist())


def test_shrinkage_improves_product_estimates(estimates, market) -> None:
    score = score_elasticities(estimates.products, market)
    assert score["rmse_shrunk"] < score["rmse_raw"]
    assert score["ci95_coverage"] > 0.75


def test_every_product_gets_a_usable_estimate(estimates, market) -> None:
    products = estimates.products
    assert len(products) == len(market.products)
    assert (products["elasticity"] < 0).all()
    assert (products["std_error"] > 0).all()
    assert set(products["reliability"]) <= {"high", "medium", "low"}
    fallback = products["source"].str.contains("category", case=False)
    assert (products.loc[fallback, "reliability"] == "low").all()


def test_lagged_features_ignore_everything_inside_the_horizon(panel) -> None:
    """Scrambling the last HORIZON weeks must not move any lagged feature of the final week."""
    last = panel["week_start"].max()
    recent = panel["week_start"] > last - pd.Timedelta(weeks=HORIZON)
    scrambled = panel.copy()
    rng = np.random.default_rng(0)
    scrambled.loc[recent, "units"] = rng.integers(50, 500, recent.sum())
    scrambled.loc[recent, "is_stockout"] = False
    scrambled.loc[recent, "on_hand_start"] = 1
    a, b = build_features(panel), build_features(scrambled)
    final = a["week_start"] == last
    pd.testing.assert_frame_equal(a.loc[final, LAGGED_FEATURES], b.loc[final, LAGGED_FEATURES])


def test_forecast_scoring_ignores_prices_set_after_the_forecast(panel) -> None:
    """Regression: accuracy was once measured with the prices and promotions later charged."""
    last = panel["week_start"].max()
    recent = panel["week_start"] > last - pd.Timedelta(weeks=HORIZON)
    changed = panel.copy()
    changed.loc[recent, ["log_price", "log_list_price"]] += 0.5
    changed.loc[recent, "promo_discount_pct"] = 0.3
    a, b = as_forecast(build_features(panel)), as_forecast(build_features(changed))
    final = a["week_start"] == last
    pd.testing.assert_frame_equal(a.loc[final, FEATURES], b.loc[final, FEATURES])


def test_lagged_features_do_use_older_weeks(panel) -> None:
    last = panel["week_start"].max()
    boundary = panel["week_start"] == last - pd.Timedelta(weeks=HORIZON)
    changed = panel.copy()
    changed.loc[boundary, "units"] += 100
    a, b = build_features(panel), build_features(changed)
    final = a["week_start"] == last
    assert (a.loc[final, "lag_4"] != b.loc[final, "lag_4"]).any()


def test_selected_model_beats_the_naive_benchmark(store) -> None:
    comparison = pd.DataFrame(latest_run(store, "forecast")["metrics"]["comparison"])
    chosen = comparison[comparison["selected"]].iloc[0]
    naive = comparison[comparison["model"] == "Seasonal naive"].iloc[0]
    assert chosen["test_wape"] < naive["test_wape"]
    assert abs(chosen["test_bias"]) < 0.15


def test_validation_folds_end_before_the_holdout(store, panel) -> None:
    folds = pd.DataFrame(latest_run(store, "forecast")["metrics"]["folds"])
    origins = pd.to_datetime(folds["origin"])
    holdout_start = panel["week_start"].max() - pd.Timedelta(weeks=TEST_WEEKS - 1)
    assert origins.nunique() >= 3
    assert (origins < holdout_start).all()


def test_selection_prefers_the_simpler_model_when_close() -> None:
    scores = pd.Series({"Poisson regression": 0.605, "Random forest": 0.62, "XGBoost": 0.600})
    assert select_model(scores) == "Poisson regression"
    scores["XGBoost"] = 0.55
    assert select_model(scores) == "XGBoost"


def test_metrics_by_hand() -> None:
    metrics = forecast_metrics(np.array([10.0, 0, 5]), np.array([8.0, 1, 5]))
    assert metrics["mae"] == pytest.approx(1)
    assert metrics["wape"] == pytest.approx(3 / 15)
    assert metrics["bias"] == pytest.approx(-1 / 15)
    assert metrics["rmse"] == pytest.approx(np.sqrt(5 / 3))


def test_saved_model_reproduces_the_stored_forecast(trained, store, panel, models_dir) -> None:
    fresh = forecast_next_weeks(load_model(models_dir), panel)
    stored = store.load("forecast_next")
    assert fresh["forecast_units"].sum() == pytest.approx(stored["forecast_units"].sum(), rel=1e-6)
    card = json.loads((models_dir / "demand_forecast.json").read_text(encoding="utf-8"))
    assert card["model"] == latest_run(store, "forecast")["model_name"]
    assert refresh_forecasts(trained, models_dir)["rows"] == len(stored)


def test_category_table_shows_the_values_used_for_pricing(estimates) -> None:
    """Each category's figure is the one its own products are drawn towards."""
    table = estimates.categories.set_index("category_id")
    used = estimates.products.groupby("category_id")["category_elasticity"]
    assert (used.nunique() == 1).all()
    np.testing.assert_allclose(used.first(), table["elasticity"])
    assert table["elasticity"].nunique() > 1
    assert (
        (table["ci_low"] < table["elasticity"]) & (table["elasticity"] < table["ci_high"])
    ).all()


@pytest.fixture(scope="module")
def backtest(panel, market, store):
    snapshot = store.load("product_snapshot")
    environment = build_environment(panel, market, snapshot, "Poisson regression", workers=1)
    baseline, competitor = SCENARIOS[0], SCENARIOS[1]
    runs = run_backtest(environment, [baseline, competitor], baseline_seeds=3, scenario_seeds=2)
    return environment, runs


def test_backtest_is_reproducible_and_paired(backtest) -> None:
    environment, runs = backtest
    again = run_backtest(environment, SCENARIOS[:1], baseline_seeds=1)
    first = runs[(runs["scenario"] == "Baseline") & (runs["seed"] == 0)].reset_index(drop=True)
    pd.testing.assert_frame_equal(first, again)


def test_backtest_summary_measures_against_existing_prices(backtest) -> None:
    summary = summarize_backtest(backtest[1]).set_index(["scenario", "strategy"])
    reference = summary.xs("Existing pricing", level="strategy")
    assert (reference["contribution_change_pct"] == 0).all()
    baseline = summary.loc["Baseline"]
    # The engine fed the truth must beat every simple rule. PricePilot itself has no such promise.
    rules = ["Cost-plus", "Competitor matching", "Fixed margin", "Rule-based"]
    ceiling = baseline.loc["Perfect information", "contribution"]
    assert ceiling > baseline.loc[rules, "contribution"].max()
    assert (summary["ci_low"] <= summary["contribution_change_pct"]).all()


def test_existing_pricing_reacts_to_a_cost_shock(backtest) -> None:
    """Regression: the reference once replayed old prices, which flattered every strategy."""
    environment, _ = backtest
    shock = next(s for s in SCENARIOS if s.cost_factor > 1)
    runs = run_backtest(
        environment, [SCENARIOS[0], shock], baseline_seeds=1, scenario_seeds=1,
        strategies=["Existing pricing", "Cost-plus"],
    ).set_index(["scenario", "strategy"])  # fmt: skip
    average = runs["revenue"] / runs["units"]
    existing = average[shock.name, "Existing pricing"] / average["Baseline", "Existing pricing"]
    assert existing > 1.05
    ratio = runs["contribution"][shock.name]
    assert ratio["Cost-plus"] / ratio["Existing pricing"] == pytest.approx(1, abs=0.10)


def test_cycle_models_only_see_the_past(backtest, panel, market) -> None:
    """Corrupting data after a decision date must not change what was believed at that date."""
    from pricepilot.simulation.backtest import _fit_cycle

    first = backtest[0].cycles[0]
    corrupted = panel.copy()
    future = corrupted["week_start"] >= market.weeks[first.week]
    corrupted.loc[future, "units"] = 9999
    again = _fit_cycle(
        corrupted, market, first.week, "Poisson regression", backtest[0].shared_error
    )
    np.testing.assert_allclose(again.elasticity, first.elasticity)
    np.testing.assert_allclose(again.base_units, first.base_units)


def test_drift_alarm_rings_when_demand_changes(trained, panel, models_dir) -> None:
    """Quiet on the data the model knows, loud after demand halves in the latest four weeks."""
    model = load_model(models_dir)
    comparison = pd.DataFrame(
        latest_run(PostgresStore(trained), "forecast")["metrics"]["comparison"]
    )
    chosen = comparison.set_index("selected").loc[True, "test_wape_4w"]
    assert not recent_accuracy(model, panel, chosen)["retrain"]
    changed = panel.copy()
    late = changed["week_start"] > changed["week_start"].max() - pd.Timedelta(weeks=4)
    changed.loc[late, "units"] = changed.loc[late, "units"] // 2
    health = recent_accuracy(model, changed, chosen)
    assert health["retrain"]
    assert health["bias"] > 0.10
