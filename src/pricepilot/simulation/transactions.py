"""Turn simulated weekly unit sales into customers, orders and order lines."""

from __future__ import annotations

import numpy as np
import pandas as pd

from pricepilot.simulation.market import Market
from pricepilot.simulation.parameters import CATEGORIES, REGIONS

WHOLESALE_TIERS = {"Bronze": 0.06, "Silver": 0.10, "Gold": 0.14}
RETAIL_COUPON = 0.05


def make_customers(market: Market, rng: np.random.Generator) -> pd.DataFrame:
    """Create the customer master with heavy-tailed purchasing activity."""
    cfg = market.config
    n = cfg.n_retail_customers + cfg.n_wholesale_customers
    wholesale = np.arange(n) >= cfg.n_retail_customers
    region_names = np.array(list(REGIONS))
    share = np.array([s for _, s, _ in REGIONS.values()])
    region = rng.choice(len(region_names), n, p=share / share.sum())
    # Guarantee that every region has both customer types, whatever the sample size.
    region[: len(region_names)] = np.arange(len(region_names))
    region[-len(region_names) :] = np.arange(len(region_names))
    states = [REGIONS[region_names[r]][0] for r in region]
    tier = rng.choice(list(WHOLESALE_TIERS), n, p=[0.5, 0.3, 0.2])
    return pd.DataFrame(
        {
            "customer_id": np.arange(1, n + 1),
            "customer_name": [
                f"{'Shop' if w else 'Customer'} {i:05d} (synthetic)"
                for i, w in enumerate(wholesale, start=1)
            ],
            "segment": np.where(wholesale, "Wholesale", "Retail"),
            "region_id": region + 1,
            "state": [s[k % len(s)] for k, s in enumerate(states)],
            "discount_tier": np.where(wholesale, tier, "None"),
            "signup_date": market.weeks[0].date(),
            "activity": rng.lognormal(0, 1.0, n),
        }
    )


def _break_into_lines(
    units: np.ndarray, new_line_prob: float, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    """Split each cell's units into order lines.

    Every unit after the first opens a new line with probability ``new_line_prob``.
    Returns the source cell of each line and its quantity; quantities sum back to ``units``.
    """
    cell = np.repeat(np.arange(len(units)), units)
    starts = rng.random(len(cell)) < new_line_prob
    starts |= np.r_[True, cell[1:] != cell[:-1]] if len(cell) else False
    line = np.cumsum(starts) - 1
    return cell[starts], np.bincount(line) if len(line) else np.empty(0, dtype=int)


def make_transactions(
    market: Market, customers: pd.DataFrame, rng: np.random.Generator
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Allocate unit sales to customers and build order headers and lines."""
    sales = market.sales.astype(int)
    product, region, week = np.nonzero(sales)
    units = sales[product, region, week]
    wholesale_share = np.array([c.wholesale_share for c in CATEGORIES])
    category = market.products["category_id"].to_numpy() - 1
    wholesale_units = rng.binomial(units, wholesale_share[category[product]])

    parts = []
    for segment, cell_units, p_new in (
        ("Wholesale", wholesale_units, 0.22),
        ("Retail", units - wholesale_units, 0.75),
    ):
        cell, quantity = _break_into_lines(cell_units, p_new, rng)
        customer = np.empty(len(cell), dtype=int)
        for r in range(len(REGIONS)):
            pool = customers[(customers["segment"] == segment) & (customers["region_id"] == r + 1)]
            rows = np.flatnonzero(region[cell] == r)
            weight = pool["activity"].to_numpy()
            customer[rows] = rng.choice(
                pool["customer_id"].to_numpy(), len(rows), p=weight / weight.sum()
            )
        parts.append(
            pd.DataFrame(
                {
                    "customer_id": customer,
                    "week": week[cell],
                    "product_id": product[cell] + 1,
                    "quantity": quantity,
                }
            )
        )
    lines = pd.concat(parts, ignore_index=True)

    # A customer places at most one order per week; all their lines that week share it.
    orders = lines[["week", "customer_id"]].drop_duplicates().sort_values(["week", "customer_id"])
    orders["transaction_id"] = np.arange(1, len(orders) + 1)
    day = rng.choice(7, len(orders), p=[0.17, 0.17, 0.16, 0.16, 0.16, 0.12, 0.06])
    orders["transaction_date"] = market.weeks[orders["week"].to_numpy()] + pd.to_timedelta(
        day, unit="D"
    )
    lines = lines.merge(orders, on=["week", "customer_id"])

    info = customers.set_index("customer_id")
    tier = info["discount_tier"].map({"None": 0.0, **WHOLESALE_TIERS})
    customer_discount = lines["customer_id"].map(tier).to_numpy(dtype=float, copy=True)
    coupon = (customer_discount == 0) & (rng.random(len(lines)) < 0.15)
    customer_discount[coupon] = RETAIL_COUPON

    p, t = lines["product_id"].to_numpy() - 1, lines["week"].to_numpy()
    lines["list_price"] = np.round(market.list_price[p, t], 2)
    lines["promo_discount_pct"] = market.promo_discount[p, t]
    lines["customer_discount_pct"] = customer_discount
    lines["unit_price"] = np.round(
        lines["list_price"] * (1 - lines["promo_discount_pct"]) * (1 - customer_discount), 2
    )
    lines["unit_cost"] = market.unit_cost[p, t]
    # One line per product per order: merge split lines that landed on the same customer.
    keys = ["transaction_id", "product_id"]
    price_columns = ["list_price", "promo_discount_pct", "unit_cost"]
    grouped = lines.groupby(keys, sort=True)
    items = grouped[[*price_columns, "customer_discount_pct", "unit_price"]].first()
    items["quantity"] = grouped["quantity"].sum()
    items = items.reset_index()
    items.insert(0, "line_id", np.arange(1, len(items) + 1))

    orders["transaction_date"] = orders["transaction_date"].dt.date
    header = orders[["transaction_id", "customer_id", "transaction_date"]].reset_index(drop=True)
    return header, items
