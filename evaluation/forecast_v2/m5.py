"""Walmart M5 as weekly item totals. Written before the data was downloaded.

Source: "M5 Forecasting Accuracy dataset", doi.org/10.5281/zenodo.12636070, CC BY 4.0.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from evaluation.forecast_v2.uci import HORIZON, WEEK
from evaluation.real_data import TEST_WEEKS


@dataclass(frozen=True)
class Stores:
    """Weekly units and prices of one series per item (or per item and state)."""

    units: pd.DataFrame
    price: pd.DataFrame
    department: pd.Series

    @classmethod
    def load(cls, folder: Path, by_state: bool = False) -> Stores:
        sales = pd.read_csv(folder / "sales_train_evaluation.csv")
        calendar = pd.read_csv(folder / "calendar.csv", parse_dates=["date"])
        prices = pd.read_csv(folder / "sell_prices.csv")
        prices["state_id"] = prices["store_id"].str[:2]
        keys = ["item_id", "state_id"] if by_state else ["item_id"]

        def name(frame: pd.DataFrame) -> pd.Series:
            return frame[keys].agg("|".join, axis=1) if by_state else frame["item_id"]

        days = [c for c in sales if c.startswith("d_")]
        monday = calendar["date"] - pd.to_timedelta(calendar["date"].dt.day_of_week, unit="D")
        week_of = pd.Series(monday.to_numpy(), index=calendar["d"])[days]
        complete = week_of.value_counts().loc[lambda n: n == 7].index.sort_values()
        daily = sales[days].groupby(name(sales)).sum()
        units = daily.T.groupby(week_of).sum().T[complete].astype(float)
        # Prices change on Saturdays, so the price on Monday is the one of the running price week.
        price_week = calendar[calendar["date"].isin(complete)].set_index("wm_yr_wk")["date"]
        price = prices.groupby([name(prices), "wm_yr_wk"])["sell_price"].mean().unstack()
        price = price[[w for w in price.columns if w in price_week.index]]
        price = price.rename(columns=price_week).reindex(index=units.index, columns=complete)
        department = sales["dept_id"].groupby(name(sales)).first()
        return cls(units, price.ffill(axis=1), department)

    @property
    def weeks(self) -> pd.DatetimeIndex:
        return pd.DatetimeIndex(self.units.columns)

    @property
    def test_start(self) -> pd.Timestamp:
        return self.weeks[-TEST_WEEKS]

    @property
    def test_origins(self) -> list[pd.Timestamp]:
        return [self.test_start + HORIZON * k * WEEK for k in range(TEST_WEEKS // HORIZON)]

    def validation_origins(self, folds: int) -> list[pd.Timestamp]:
        return [self.test_start - HORIZON * k * WEEK for k in range(folds, 0, -1)]

    def history(self, origin: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
        past = self.weeks < origin
        return self.units.loc[:, past], self.price.loc[:, past]

    def groups(self, origin: pd.Timestamp) -> pd.Series:
        return self.department

    def outcome(self, origin: pd.Timestamp, products: pd.Index) -> pd.Series:
        block = (self.weeks >= origin) & (self.weeks < origin + HORIZON * WEEK)
        assert block.sum() == HORIZON, "the outcome needs four complete weeks"
        return self.units.loc[products, block].sum(axis=1)

    def eligible(self, origin: pd.Timestamp) -> pd.Index:
        """The same rule as for the UCI products."""
        sold = self.history(origin)[0].gt(0)
        rule = (
            sold.loc[:, sold.columns < origin - 51 * WEEK].any(axis=1)
            & (sold.sum(axis=1) >= 26)
            & sold.iloc[:, -13:].any(axis=1)
        )
        return sold.index[rule]
