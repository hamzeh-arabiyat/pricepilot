"""What a test market must offer. Authors of test markets see only this file.

A market first produces two years of company records. It then runs week by week: the company sees
a quote, sets list prices, and customers respond. The pricing system under test sees nothing but
``history`` and ``quote``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np
import pandas as pd

HISTORY_WEEKS = 104
EVALUATION_WEEKS = 24

CATALOGUE_COLUMNS = [
    "product_id",  # 1..n, in row order
    "product_name",
    "category",
    "supplier",
    "launch_week",  # 0 for products sold from the first week
    "variable_cost",  # freight, picking, packing and card fees per unit sold
    "lead_time_weeks",
]
HISTORY_COLUMNS = [
    "product_id",
    "week",  # 0..HISTORY_WEEKS - 1
    "units",  # units sold, never more than stock allowed
    "list_price",
    "discount",  # promotion as a fraction of list price, 0 when none
    "unit_cost",  # landed cost known to the company in that week
    "competitor_price",  # average of the rivals' prices, NaN when unknown
    "on_hand_start",
    "stockout",  # True if demand exceeded stock
]
QUOTE_COLUMNS = [
    "product_id",
    "list_price",  # price in force until now
    "discount",  # promotion already planned for this week
    "unit_cost",
    "competitor_price",
    "on_hand",
    "on_order",
]
OUTCOME_COLUMNS = [
    "product_id",
    "units",
    "revenue",  # after promotions and after refunds for returned goods
    "contribution",  # revenue less product cost, variable cost and the cost of returns
    "stockout",
]


class World(ABC):
    """One market. The same ``market_seed`` always gives the same products and history."""

    name: str
    description: str

    @abstractmethod
    def __init__(self, market_seed: int, n_products: int = 300) -> None: ...

    @property
    @abstractmethod
    def catalogue(self) -> pd.DataFrame:
        """One row per product with CATALOGUE_COLUMNS."""

    @property
    @abstractmethod
    def history(self) -> pd.DataFrame:
        """HISTORY_COLUMNS, one row per product and week since launch, as the company recorded it."""

    @abstractmethod
    def reset(self, luck_seed: int) -> None:
        """Return to the end of the history. ``luck_seed`` fixes all later randomness, so two
        pricing systems run with the same seed meet the same shocks and customers."""

    @abstractmethod
    def quote(self) -> pd.DataFrame:
        """QUOTE_COLUMNS: what the company knows at the start of the current week."""

    @abstractmethod
    def management_prices(self) -> np.ndarray:
        """List prices the present managers would set this week, given what they can see."""

    @abstractmethod
    def step(self, list_price: np.ndarray) -> pd.DataFrame:
        """Sell for one week at these list prices, return OUTCOME_COLUMNS and move on a week."""

    @abstractmethod
    def true_elasticity(self) -> np.ndarray:
        """Own-price elasticity of each product at today's prices. For scoring only."""

    @abstractmethod
    def later_contribution(self) -> float:
        """Expected contribution over the 13 weeks after now if managers' own pricing resumed.

        Reveals strategies that earn today by driving customers away. For scoring only."""
