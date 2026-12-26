"""Build the observable tables: what a real company would have in its systems."""

from __future__ import annotations

import numpy as np
import pandas as pd

from pricepilot.simulation.market import Market, return_rates
from pricepilot.simulation.parameters import CATEGORIES, COMPETITORS, REGIONS
from pricepilot.simulation.transactions import make_customers, make_transactions


def _competitor_feed(market: Market, rng: np.random.Generator) -> pd.DataFrame:
    """Observed competitor prices, with gaps, scraper outages and a few corrupt values."""
    cfg = market.config
    observed = ~np.isnan(market.competitor_price)
    observed &= rng.random(observed.shape) > cfg.competitor_missing_rate
    observed &= market.launched[None]
    for _ in range(4):  # multi-week outages of one competitor's feed
        rival, start = int(rng.integers(len(COMPETITORS))), int(rng.integers(5, cfg.n_weeks - 10))
        observed[rival, :, start : start + int(rng.integers(2, 5))] = False
    c, p, t = np.nonzero(observed)
    price = market.competitor_price[c, p, t].copy()
    corrupt = rng.random(len(price)) < cfg.competitor_error_rate
    price[corrupt] = np.round(price[corrupt] * rng.choice([0.01, 10, 100], corrupt.sum()), 2)
    return pd.DataFrame(
        {
            "competitor_id": c + 1,
            "product_id": p + 1,
            "observed_date": market.weeks[t].date,
            "price": price,
        }
    )


def _returned_goods(market: Market) -> pd.DataFrame:
    """Units sent back one to three weeks after the sale. Later returns are not known yet."""
    rng = np.random.default_rng([market.config.seed, 177])
    sold = market.sales.sum(axis=1).astype(int)
    back = rng.binomial(sold, return_rates(market)[:, None])
    first = rng.binomial(back, 0.5)
    second = rng.binomial(back - first, 0.6)
    arrived = np.zeros_like(back)
    for lag, part in ((1, first), (2, second), (3, back - first - second)):
        arrived[:, lag:] += part[:, :-lag]
    p, t = np.nonzero(arrived)
    return pd.DataFrame(
        {"product_id": p + 1, "week_start": market.weeks[t].date, "quantity": arrived[p, t]}
    )


def observable_tables(market: Market) -> dict[str, pd.DataFrame]:
    """Return every raw source table, excluding all hidden parameters."""
    cfg = market.config
    rng_customers, rng_orders, rng_feed = (
        np.random.default_rng(s) for s in np.random.SeedSequence([cfg.seed, 99]).spawn(3)
    )
    customers = make_customers(market, rng_customers)
    transactions, items = make_transactions(market, customers, rng_orders)
    launch = market.weeks[market.products["launch_week"].to_numpy()]
    products = market.products[
        ["product_id", "sku", "product_name", "category_id", "supplier_id", "brand_tier"]
    ].assign(variable_cost=market.products["variable_cost"], launch_date=launch.date)

    p, t = np.nonzero(market.launched)
    prices = pd.DataFrame(
        {
            "product_id": p + 1,
            "week_start": market.weeks[t].date,
            "list_price": np.round(market.list_price[p, t], 2),
            "promo_discount_pct": market.promo_discount[p, t],
            "unit_cost": market.unit_cost[p, t],
        }
    )
    p, r, t = np.nonzero(np.broadcast_to(market.launched[:, None, :], market.sales.shape))
    inventory = pd.DataFrame(
        {
            "product_id": p + 1,
            "region_id": r + 1,
            "week_start": market.weeks[t].date,
            "on_hand_start": market.on_hand_start[p, r, t].astype(int),
            "units_received": market.received[p, r, t].astype(int),
            "on_hand_end": market.on_hand_end[p, r, t].astype(int),
            "on_order": market.on_order[p, r, t].astype(int),
        }
    )
    return {
        "categories": pd.DataFrame(
            {
                "category_id": range(1, len(CATEGORIES) + 1),
                "category_code": [c.code for c in CATEGORIES],
                "category_name": [c.name for c in CATEGORIES],
            }
        ),
        "regions": pd.DataFrame(
            {"region_id": range(1, len(REGIONS) + 1), "region_name": list(REGIONS)}
        ),
        "suppliers": market.suppliers,
        "products": products,
        "customers": customers.drop(columns="activity"),
        "competitors": pd.DataFrame(
            {
                "competitor_id": range(1, len(COMPETITORS) + 1),
                "competitor_name": list(COMPETITORS),
                "competitor_type": [v[2] for v in COMPETITORS.values()],
            }
        ),
        "promotions": market.promotions,
        "promotion_products": market.promotion_products,
        "product_prices": prices,
        "competitor_prices": _competitor_feed(market, rng_feed),
        "inventory_snapshots": inventory,
        "transactions": transactions,
        "transaction_items": items,
        "returns": _returned_goods(market),
    }


def next_competitor_feed(last_feed: pd.DataFrame, as_of: pd.Timestamp, seed: int) -> pd.DataFrame:
    """Synthetic competitor feed for a week after the generated history.

    Stands in for a live price scraper in the daily workflow. It is deterministic per week, so
    a retried workflow run produces the same rows. About one product in twelve sees a real move.

    ``last_feed`` holds the latest accepted price per competitor and product.
    """
    rng = np.random.default_rng([seed, as_of.toordinal()])
    feed = last_feed.sort_values(["competitor_id", "product_id"]).reset_index(drop=True)
    change = rng.normal(0, 0.01, len(feed))
    moved = rng.random(len(feed)) < 0.08
    change[moved] = rng.choice([-1, -1, 1], moved.sum()) * rng.uniform(0.06, 0.20, moved.sum())
    price = np.round(feed["price"].to_numpy(dtype=float) * (1 + change), 2)
    keep = rng.random(len(feed)) > 0.05
    return pd.DataFrame(
        {
            "competitor_id": feed["competitor_id"],
            "product_id": feed["product_id"],
            "observed_date": as_of.date(),
            "price": np.maximum(price, 0.01),
        }
    )[keep].reset_index(drop=True)
