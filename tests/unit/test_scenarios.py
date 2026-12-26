"""What-if projections: hand-checked money, units and limits."""

import pytest

from pricepilot.services.scenarios import ScenarioRequest, simulate_scenario


@pytest.fixture
def one(optimizer_inputs):
    """100 units at a list price of 100, unit cost 60, elasticity -2, 90% of list invoiced.

    Elasticity and demand are certain here, so the results can be checked by hand.
    """
    row = optimizer_inputs.iloc[[0]].reset_index(drop=True)
    return row.assign(
        category_name="Tires", current_price=100.0, unit_cost=60.0, base_units=100.0,
        elasticity=-2.0, price_realization=0.9, cross_elasticity=0.5, variable_cost=0.0,
        available_units=1e6, reference_price=100.0, return_rate=0.0, fee_rate=0.0,
        std_error=0.0, demand_error=0.0,
    )  # fmt: skip


def test_revenue_counts_only_what_customers_pay(one) -> None:
    result = simulate_scenario(one, ScenarioRequest())
    assert result.baseline.revenue == pytest.approx(9_000)
    assert result.baseline.contribution == pytest.approx(3_000)
    assert result.scenario == result.baseline


def test_each_shock_moves_the_right_amount(one) -> None:
    dearer = simulate_scenario(one, ScenarioRequest(cost_change=0.10)).scenario
    assert dearer.contribution == pytest.approx(100 * (90 - 66))
    weaker = simulate_scenario(one, ScenarioRequest(demand_change=-0.20)).scenario
    assert weaker.units == pytest.approx(80)
    higher = simulate_scenario(one, ScenarioRequest(price_change=0.05)).scenario
    assert higher.units == pytest.approx(100 * 1.05**-2)
    assert higher.revenue == pytest.approx(higher.units * 105 * 0.9)
    assert higher.contribution == pytest.approx(higher.units * (94.5 - 60) - 5)  # cost of a change
    rivals = simulate_scenario(one, ScenarioRequest(competitor_change=-0.10)).scenario
    assert rivals.units == pytest.approx(100 * 0.9**0.5)


def test_sales_cannot_exceed_the_stock(one) -> None:
    short = one.assign(available_units=50.0)
    assert simulate_scenario(short, ScenarioRequest()).baseline.units == 50


def test_unknown_products_are_reported(one) -> None:
    with pytest.raises(LookupError):
        simulate_scenario(one, ScenarioRequest(category="Boats"))
