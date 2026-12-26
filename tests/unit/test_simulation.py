import multiprocessing

import numpy as np
import pandas as pd
import pytest

from pricepilot.simulation.backtest import worker_pool
from pricepilot.simulation.export import next_competitor_feed, observable_tables
from pricepilot.simulation.market import expected_demand, management_price, simulate_market
from pricepilot.simulation.parameters import SimulationConfig
from pricepilot.simulation.transactions import _break_into_lines


def test_same_seed_reproduces_and_different_seed_does_not(market) -> None:
    again = simulate_market(market.config)
    np.testing.assert_array_equal(market.sales, again.sales)
    np.testing.assert_array_equal(market.list_price, again.list_price)
    other = simulate_market(SimulationConfig(60, 300, 40, seed=12))
    assert not np.array_equal(market.sales, other.sales)


def test_line_items_reconcile_to_simulated_sales(market, tables) -> None:
    lines = tables["transaction_items"]
    assert lines["quantity"].sum() == market.sales.sum()
    by_product = lines.groupby("product_id")["quantity"].sum()
    expected = market.sales.sum(axis=(1, 2))
    np.testing.assert_array_equal(
        by_product.reindex(range(1, len(expected) + 1), fill_value=0), expected
    )


def test_inventory_identity_and_no_overselling(market) -> None:
    np.testing.assert_allclose(market.on_hand_start - market.sales, market.on_hand_end)
    assert (market.sales <= market.on_hand_start).all()
    assert (market.sales <= market.latent_demand).all()
    np.testing.assert_allclose(
        market.on_hand_end[:, :, :-1] + market.received[:, :, 1:], market.on_hand_start[:, :, 1:]
    )


def test_zero_demand_and_stockouts_are_distinguishable(market) -> None:
    live = np.broadcast_to(market.launched[:, None, :], market.sales.shape)
    zero = (market.sales == 0) & live
    empty = (market.on_hand_end == 0) & live
    assert (zero & ~empty).any()
    assert (empty & ~zero).any()


def test_demand_uses_the_documented_elasticity(market) -> None:
    promo = np.zeros_like(market.list_price, dtype=bool)
    base = expected_demand(market, market.list_price, market.competitor_mean, promo)
    higher = expected_demand(market, market.list_price * 1.1, market.competitor_mean, promo)
    implied = np.log(higher / base)[:, 0, 0] / np.log(1.1)
    np.testing.assert_allclose(implied, market.elasticity)


def test_price_is_endogenous_by_construction() -> None:
    """Management reacts to demand shocks, so price and the hidden shock must correlate."""

    def correlation(price_on_shock: float) -> float:
        cfg = SimulationConfig(150, 300, 40, seed=5, price_on_shock=price_on_shock)
        m = simulate_market(cfg)
        price = np.log(m.list_price) - np.log(m.unit_cost)
        price = price - price.mean(axis=1, keepdims=True)
        return float(np.corrcoef(price.ravel(), m.xi.ravel())[0, 1])

    assert correlation(0.25) > 0.15
    assert abs(correlation(0.0)) < 0.05


def test_products_are_not_sold_before_launch(market) -> None:
    before = ~market.launched
    assert before.any()
    assert market.sales.sum(axis=1)[before].sum() == 0


def test_competitor_feed_has_gaps_and_errors(market) -> None:
    feed = observable_tables(market)["competitor_prices"]
    possible = (~np.isnan(market.competitor_price) & market.launched[None]).sum()
    assert 0.75 < len(feed) / possible < 0.93
    ratio = feed["price"] / feed.groupby("product_id")["price"].transform("median")
    assert (ratio > 5).any() or (ratio < 0.2).any()


def test_next_feed_is_deterministic_per_week() -> None:
    last = pd.DataFrame({"competitor_id": [1, 2] * 50, "product_id": range(100), "price": 20.0})
    monday = pd.Timestamp("2026-11-30")
    a = next_competitor_feed(last, monday, 1)
    b = next_competitor_feed(last.sample(frac=1, random_state=0), monday, 1)
    pd.testing.assert_frame_equal(a, b)
    assert not a.equals(next_competitor_feed(last, monday + pd.Timedelta(days=7), 1))


@pytest.mark.parametrize("probability", [0.0, 0.3, 1.0])
def test_break_into_lines_preserves_units(probability, rng) -> None:
    units = np.array([1, 7, 3])
    cell, quantity = _break_into_lines(units, probability, rng)
    np.testing.assert_array_equal(np.bincount(cell, weights=quantity), units)


def test_unknown_scale_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown scale"):
        SimulationConfig.for_scale("huge", 1)


def test_workers_start_fresh_on_every_platform() -> None:
    """Copying a process whose numerical libraries run threads can freeze it on Linux."""
    with worker_pool(1) as pool:
        assert pool.submit(_process_type).result(timeout=60) == "SpawnProcess"


def _process_type() -> str:
    return type(multiprocessing.current_process()).__name__


def test_prices_suit_the_part_and_not_only_the_category() -> None:
    market = simulate_market(SimulationConfig(400, 300, 40, seed=5))
    part = market.products["product_name"].str.extract(r"^\S+ (.+) \d+$")[0]
    typical = pd.Series(market.list_price[:, 0]).groupby(part).median()
    assert typical["Coolant 1gal"] < 40 < 90 < typical["Radiator"]
    assert typical["Spark Plug Set"] < 80 < typical["Timing Belt Kit"]
    assert typical["Oil Filter"] < typical["Transmission Filter Kit"]


def test_management_rule_reproduces_its_own_history(market) -> None:
    """The backtest re-runs this rule, so it must be the one that made the historical prices."""
    price = market.list_price[:, 0]
    for t in range(1, market.config.n_weeks):
        rival_move = market.competitor_mean[:, t] / market.competitor_mean[:, 0]
        target = management_price(
            market.config, market.products, market.unit_cost[:, t], rival_move,
            market.xi[:, t], market.price_noise[:, t],
        )  # fmt: skip
        price = np.where(market.price_review[:, t], target, price)
        np.testing.assert_allclose(price, market.list_price[:, t])
