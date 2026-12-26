"""Build the product x region x week estimation panel from observable data only."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import Engine

from pricepilot.database.queries import read_sql

LAUNCH_RAMP_WEEKS = 10
INSTRUMENT_LAG_WEEKS = 5
STOCK_CHECK_WEEKS = 13

_PANEL_SQL = """
SELECT w.product_id, w.region_id, w.week_start, p.category_id, p.supplier_id, p.brand_tier,
       w.units, w.list_price, w.promo_discount_pct, w.unit_cost, w.is_stockout,
       w.on_hand_start, p.launch_date
FROM mv_product_week w
JOIN products p USING (product_id)
ORDER BY w.product_id, w.region_id, w.week_start
"""

_COMPETITOR_SQL = """
SELECT product_id, competitor_id, observed_date AS week_start, price FROM competitor_prices
"""


def constant_basket_competitor_price(quotes: pd.DataFrame, weeks: pd.Index) -> pd.DataFrame:
    """Average competitor price per product and week over a constant set of competitors.

    Averaging only the quotes seen each week would move whenever a cheap competitor's quote is
    missing, even if no price changed. Each competitor's last quote is therefore carried forward
    before averaging (and its first quote backward, for weeks before it was first seen).
    """
    wide = quotes.pivot_table(
        index="week_start", columns=["product_id", "competitor_id"], values="price"
    )
    wide.index = pd.to_datetime(wide.index)
    wide = wide.reindex(weeks.union(wide.index)).ffill().bfill().loc[weeks]
    average = np.exp(np.log(wide).T.groupby(level="product_id").mean())
    return (
        average.rename_axis(columns="week_start").stack().rename("competitor_price").reset_index()
    )


def load_panel(engine: Engine) -> pd.DataFrame:
    """Load the weekly panel and add the regressors used by every model."""
    return prepare_panel(read_sql(engine, _PANEL_SQL), read_sql(engine, _COMPETITOR_SQL))


def prepare_panel(panel: pd.DataFrame, quotes: pd.DataFrame) -> pd.DataFrame:
    """Add log regressors, instruments and sample flags."""
    panel["week_start"] = pd.to_datetime(panel["week_start"])
    weeks = pd.Index(np.sort(panel["week_start"].unique()))
    competitor = constant_basket_competitor_price(quotes, weeks)
    panel = panel.merge(competitor, on=["product_id", "week_start"], how="left")
    panel = panel.sort_values(["product_id", "region_id", "week_start"], ignore_index=True)
    series = panel.groupby(["product_id", "region_id"], sort=False)
    # A product no competitor carries contributes no cross-price variation.
    panel["competitor_observed"] = panel["competitor_price"].notna()
    panel["competitor_price"] = panel["competitor_price"].fillna(panel["list_price"].median())

    panel["promo"] = (panel["promo_discount_pct"] > 0).astype(float)
    panel["log_list_price"] = np.log(panel["list_price"])
    panel["log_price"] = panel["log_list_price"] + np.log1p(-panel["promo_discount_pct"])
    panel["log_competitor"] = np.log(panel["competitor_price"])
    panel["log_cost"] = np.log(panel["unit_cost"])
    lagged = series["unit_cost"].shift(INSTRUMENT_LAG_WEEKS)
    panel["log_cost_lag"] = np.log(lagged.fillna(series["unit_cost"].transform("first")))

    first_week = panel["week_start"].min()
    launch = pd.to_datetime(panel["launch_date"])
    ramping = (launch > first_week) & (
        panel["week_start"] < launch + pd.Timedelta(weeks=LAUNCH_RAMP_WEEKS)
    )
    # Launch weeks are still building distribution.
    panel["usable"] = enough_opening_stock(panel) & ~ramping
    return panel


def enough_opening_stock(panel: pd.DataFrame) -> pd.Series:
    """Weeks that opened with enough stock to make running out unlikely.

    Dropping only the weeks that did run out would select on demand itself: weeks with high
    demand would go missing and customers would look less price-sensitive than they are. The
    threshold uses past sales only: their mean plus two standard deviations of the noise typical
    of weekly unit sales. Unknown stock is treated as sufficient.
    """
    keys = [panel["product_id"], panel["region_id"]]
    past = panel["units"].astype(float).groupby(keys).shift(1)
    mean = past.groupby(keys).rolling(STOCK_CHECK_WEEKS, min_periods=1).mean()
    mean = mean.reset_index(level=[0, 1], drop=True).reindex(panel.index)
    mean = mean.fillna(panel["units"])  # first week of each series
    needed = mean + 2 * np.sqrt(mean + 0.15 * mean**2 + 0.1)
    return panel["on_hand_start"].isna() | (panel["on_hand_start"] >= needed)
