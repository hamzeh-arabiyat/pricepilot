"""UCI Online Retail II as it was known on any past Monday.

A sale that was cancelled later still counts as a sale until the day of its cancellation. The
original evaluation removed such sales everywhere, which used information from the future.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np
import pandas as pd

from evaluation.forecast_v2.features import category_of
from evaluation.real_data import TEST_WEEKS, read_lines

HORIZON = 4
WEEK = pd.Timedelta(weeks=1)


def mark_lines(raw: pd.DataFrame, keep_repeats: bool = True) -> tuple[pd.DataFrame, dict]:
    """Product sales with the time at which each was cancelled in full (NaT if never).

    Args:
        keep_repeats: Drop only the copies caused by the overlap of the two yearly sheets. The
            original rule also dropped repeated lines inside one invoice.
    """
    counts = {"raw lines": len(raw)}
    lines = raw.reset_index(drop=True)
    backwards = np.flatnonzero(lines["time"].diff() < -pd.Timedelta(days=3))
    second = np.arange(len(lines)) >= (backwards[0] if len(backwards) else len(lines))
    if keep_repeats:
        copy = second & lines["Invoice"].isin(lines.loc[~second, "Invoice"].unique()).to_numpy()
    else:
        copy = lines.duplicated().to_numpy()
    counts["copied or repeated lines"] = int(copy.sum())
    lines = lines[~copy]
    lines = lines[lines["StockCode"].str.fullmatch(r"\d{5}[A-Z]*") & (lines["Price"] > 0)]
    void = lines["Invoice"].str.startswith("C")
    sales = lines[~void & (lines["Quantity"] > 0)].reset_index(names="row").sort_values("time")
    voids = lines[void & lines["customer"].notna()].sort_values("time")
    keys = ["customer", "StockCode", "Quantity"]
    pairs = pd.merge_asof(
        voids.assign(Quantity=-voids["Quantity"])[[*keys, "time"]].assign(void=voids["time"]),
        sales.loc[sales["customer"].notna(), [*keys, "time", "row"]],
        on="time",
        by=keys,
        tolerance=pd.Timedelta(days=30),
    ).dropna(subset=["row"])
    cancelled = pairs.groupby("row")["void"].min()
    sales["cancelled_at"] = cancelled.astype(sales["time"].dtype).reindex(sales["row"]).to_numpy()
    counts |= {
        "sales lines": len(sales),
        "cancelled later": int(sales["cancelled_at"].notna().sum()),
    }
    day = sales["time"].dt.normalize()
    sales["week"] = day - pd.to_timedelta(day.dt.day_of_week, unit="D")
    return sales.drop(columns="row").reset_index(drop=True), counts


@dataclass(frozen=True)
class Sales:
    """Order lines plus the calendar of complete weeks."""

    lines: pd.DataFrame
    counts: dict

    @classmethod
    def load(cls, path: Path, keep_repeats: bool = True) -> Sales:
        lines, counts = mark_lines(read_lines(path), keep_repeats)
        first, last = lines["time"].min().normalize(), lines["time"].max().normalize()
        start = first + pd.Timedelta(days=(7 - first.weekday()) % 7)
        end = last - pd.Timedelta(days=last.weekday() + (0 if last.weekday() == 6 else 7))
        return cls(lines[lines["week"].between(start, end)].reset_index(drop=True), counts)

    @cached_property
    def weeks(self) -> pd.DatetimeIndex:
        return pd.date_range(self.lines["week"].min(), self.lines["week"].max(), freq="7D")

    @cached_property
    def test_start(self) -> pd.Timestamp:
        return self.weeks[-TEST_WEEKS]

    @property
    def test_origins(self) -> list[pd.Timestamp]:
        return [self.test_start + HORIZON * k * WEEK for k in range(TEST_WEEKS // HORIZON)]

    def validation_origins(self, folds: int) -> list[pd.Timestamp]:
        """Four-week periods that end where the test period starts, oldest first."""
        return [self.test_start - HORIZON * k * WEEK for k in range(folds, 0, -1)]

    def known(self, origin: pd.Timestamp) -> pd.DataFrame:
        """Sales made before ``origin`` and not cancelled by then."""
        lines = self.lines
        return lines[(lines["time"] < origin) & ~(lines["cancelled_at"] < origin)]

    def matrix(self, lines: pd.DataFrame) -> pd.DataFrame:
        """Units by product and complete week. No sale is a zero, before and after launch."""
        units = lines.groupby(["StockCode", "week"])["Quantity"].sum().unstack(fill_value=0)
        return units.reindex(columns=self.weeks, fill_value=0).astype(float)

    @cached_property
    def shipped(self) -> pd.DataFrame:
        """The outcome that forecasts are scored on: sales that were not cancelled in full."""
        return self.matrix(self.lines[self.lines["cancelled_at"].isna()])

    @cached_property
    def ordered(self) -> pd.DataFrame:
        """A second outcome: everything ordered, cancelled or not."""
        return self.matrix(self.lines)

    def history(self, origin: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Units and prices per product and week, as known at ``origin``."""
        known = self.known(origin)
        known, weeks = known[known["week"] < origin], self.weeks[self.weeks < origin]
        units = self.matrix(known)[weeks]
        price = known.groupby(["StockCode", "week"])["Price"].median().unstack()
        return units, price.reindex(index=units.index, columns=weeks).ffill(axis=1)

    def groups(self, origin: pd.Timestamp) -> pd.Series:
        """Category of each product, read from the first description on record."""
        return category_of(self.known(origin).groupby("StockCode")["Description"].first())

    def outcome(self, origin: pd.Timestamp, products, ordered: bool = False) -> pd.Series:
        """Units per product in the four weeks from ``origin``."""
        units = self.ordered if ordered else self.shipped
        block = [w for w in self.weeks if origin <= w < origin + HORIZON * WEEK]
        assert len(block) == HORIZON, "the outcome needs four complete weeks"
        return units[block].sum(axis=1).reindex(products, fill_value=0.0)

    def eligible(self, origin: pd.Timestamp) -> pd.Index:
        """Rule 7 of the original protocol, applied with what was known at ``origin``."""
        sold = self.matrix(self.known(origin)).gt(0)
        before = sold.loc[:, sold.columns < origin]
        week = before.columns
        rule = (
            before.loc[:, week < origin - 51 * WEEK].any(axis=1)
            & (before.sum(axis=1) >= 26)
            & before.loc[:, week >= origin - 13 * WEEK].any(axis=1)
        )
        return before.index[rule]
