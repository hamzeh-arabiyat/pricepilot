"""Contribution per unit. One definition, used by the engine, scenarios, backtest and SQL views.

contribution = net price - landed cost - freight and handling - payment fee - cost of returns

A returned unit refunds its price and goes back into stock at cost. Its outbound freight is lost,
sending it back costs the same again, and the payment fee is not refunded.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _column(products: pd.DataFrame, name: str, default: float) -> np.ndarray:
    if name not in products:
        return np.full(len(products), default)
    return products[name].fillna(default).to_numpy(dtype=float)


def rates(products: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Return rate and payment fee rate of each product; zero when unknown."""
    return _column(products, "return_rate", 0.0), _column(products, "fee_rate", 0.0)


def unit_contribution(products: pd.DataFrame, net_price: np.ndarray) -> np.ndarray:
    """Contribution per unit sold at net prices given as products x anything."""
    returned, fee = rates(products)
    shape = (-1,) + (1,) * (np.ndim(net_price) - 1)
    cost = products["unit_cost"].to_numpy(dtype=float)
    handling = products["variable_cost"].to_numpy(dtype=float)
    fixed = cost * (1 - returned) + handling * (1 + returned)
    return net_price * (1 - returned - fee).reshape(shape) - fixed.reshape(shape)


def net_price_for_margin(products: pd.DataFrame, margin: float) -> np.ndarray:
    """Lowest net price that leaves ``margin`` of net revenue as contribution."""
    returned, fee = rates(products)
    cost = products["unit_cost"].to_numpy(dtype=float)
    handling = products["variable_cost"].to_numpy(dtype=float)
    return (cost * (1 - returned) + handling * (1 + returned)) / np.maximum(
        1 - returned - fee - margin, 0.05
    )
