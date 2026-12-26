"""Estimators are checked against data whose true coefficients are known."""

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm

from pricepilot.econometrics.elasticity import _pool
from pricepilot.econometrics.fixed_effects import demean, drop_all_zero_groups, ols, poisson
from pricepilot.econometrics.panel import constant_basket_competitor_price


@pytest.fixture
def small_panel(rng):
    n_units, n_periods = 12, 40
    unit = np.repeat(np.arange(n_units), n_periods)
    period = np.tile(np.arange(n_periods), n_units)
    x = rng.normal(size=(len(unit), 2)) + 0.3 * unit[:, None] / n_units
    eta = 0.5 + 0.05 * unit + 0.3 * np.sin(period / 5) + x @ [-0.8, 0.4]
    return unit, period, x, eta, rng


def _dummies(*groups):
    return np.column_stack(
        [pd.get_dummies(g, drop_first=i > 0).to_numpy(float) for i, g in enumerate(groups)]
    )


def test_ols_matches_dummy_variable_regression(small_panel) -> None:
    unit, period, x, eta, rng = small_panel
    y = eta + rng.normal(0, 0.2, len(eta))
    fit = ols(y, x, ["a", "b"], [unit, period], unit)
    full = sm.OLS(y, np.column_stack([x, _dummies(unit, period)])).fit()
    np.testing.assert_allclose(fit.coefficients, full.params[:2], atol=1e-8)


def test_poisson_matches_statsmodels_glm_with_clustered_errors(small_panel) -> None:
    unit, period, x, eta, rng = small_panel
    y = rng.poisson(np.exp(eta))
    fit = poisson(y, x, ["a", "b"], [unit, period], unit)
    glm = sm.GLM(y, np.column_stack([x, _dummies(unit, period)]), family=sm.families.Poisson()).fit(
        cov_type="cluster", cov_kwds={"groups": unit, "use_correction": False}
    )
    assert fit.converged
    np.testing.assert_allclose(fit.coefficients, glm.params[:2], atol=1e-6)
    correction = np.sqrt(12 / 11)
    np.testing.assert_allclose(
        [fit.std_error("a"), fit.std_error("b")], glm.bse[:2] * correction, rtol=1e-4
    )


def test_result_table_and_lookup(small_panel) -> None:
    unit, period, x, eta, rng = small_panel
    fit = poisson(rng.poisson(np.exp(eta)), x, ["a", "b"], [unit, period], unit)
    row = fit.table().set_index("term").loc["a"]
    assert row["ci_low"] < fit["a"] < row["ci_high"]
    assert row["ci_low"] < -0.8 < row["ci_high"]
    assert row["p_value"] < 0.01


def test_demean_removes_every_group_mean(rng) -> None:
    a, b, w = rng.integers(0, 5, 300), rng.integers(0, 7, 300), rng.uniform(0.5, 2, 300)
    out = demean(rng.normal(size=(300, 1)), [a, b], w)[:, 0]
    for g in (a, b):
        np.testing.assert_allclose(np.bincount(g, weights=w * out), 0, atol=1e-5)


def test_all_zero_groups_are_dropped_transitively() -> None:
    y = np.array([0, 0, 0, 1, 2])
    a = np.array([0, 0, 1, 1, 1])  # group 0 is all zero
    b = np.array([0, 1, 0, 1, 2])  # dropping it leaves b == 0 all zero too
    np.testing.assert_array_equal(
        drop_all_zero_groups(y, [a, b]), [False, False, False, True, True]
    )


def test_pooling_recovers_mean_and_spread(rng) -> None:
    truth = rng.normal(-2.5, 0.5, 400)
    se = rng.uniform(0.2, 0.8, 400)
    data = pd.DataFrame({"raw_elasticity": rng.normal(truth, se), "raw_std_error": se})
    mean, variance, tau2 = _pool(data)
    assert mean == pytest.approx(-2.5, abs=3 * np.sqrt(variance))
    assert np.sqrt(tau2) == pytest.approx(0.5, abs=0.1)


def test_missing_competitor_quote_does_not_move_the_average() -> None:
    weeks = pd.date_range("2026-01-05", periods=3, freq="7D")
    quotes = pd.DataFrame(
        {
            "product_id": 1,
            "competitor_id": [1, 2, 1, 1, 2],
            "week_start": [weeks[0], weeks[0], weeks[1], weeks[2], weeks[2]],
            "price": [10.0, 20.0, 10.0, 10.0, 20.0],
        }
    )
    out = constant_basket_competitor_price(quotes, pd.Index(weeks))
    np.testing.assert_allclose(out["competitor_price"], np.sqrt(200))
