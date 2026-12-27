"""What order lines with customers and countries say about every product at a forecast origin.

The features that need weekly totals only are in ``pricepilot.forecasting.direct``.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from pricepilot.forecasting.direct import WINDOWS, _ratio

# First match wins. The words come from general retail language, not from forecast errors.
CATEGORY_WORDS = {
    "christmas": r"CHRISTMAS|XMAS|ADVENT|SANTA|REINDEER|SNOWM|SNOWFLAKE|ROBIN|NOEL|STOCKING|BAUBLE",
    "easter": r"EASTER|BUNNY|CHICK\b",
    "bags": r"\bBAGS?\b|SHOPPER|BASKET|RUCKSACK",
    "lighting": r"LIGHT|LAMP|LANTERN|CANDLE|T-LIGHT|TLIGHT",
    "kitchen": r"\bMUGS?\b|CUP|PLATE|BOWL|CAKE|TEA|COFFEE|KITCHEN|SPOON|JAR|TIN\b|TINS\b|BAKING|JUG"
    r"|LUNCH|BOTTLE|DISH|TRAY|NAPKIN|TOWEL|APRON|GLASS",
    "stationery": r"CARD|PAPER|WRAP|PENCIL|\bPENS?\b|NOTEBOOK|STICKER|TAPE|RIBBON|STAMP|BOOK|CHALK",
    "toys": r"TOY|DOLL|GAME|PUZZLE|PLAY|CHILD|KIDS|BABY|SOLDIER|SPACEBOY|JIGSAW",
    "jewellery": r"NECKLACE|BRACELET|EARRING|RING\b|JEWEL|BROOCH|HAIR",
    "garden": r"GARDEN|PLANT|FLOWER|HERB|PARASOL|PICNIC|SEED|BIRD",
    "decoration": r"HEART|SIGN|FRAME|CLOCK|MIRROR|DECORATION|HANGING|HOLDER|BUNTING|CUSHION"
    r"|ORNAMENT|DOORMAT|WALL|DRAWER|KNOB|HOOK|BOX",
}


def category_of(descriptions: pd.Series) -> pd.Series:
    """Product group from the words of its description."""
    text = descriptions.fillna("").astype(str).str.upper()
    group = pd.Series("other", index=text.index)
    for name, words in reversed(CATEGORY_WORDS.items()):
        group[text.str.contains(re.sub(r"\((?!\?)", "(?:", words))] = name
    return group


def line_features(
    lines: pd.DataFrame, origin: pd.Timestamp, bulk_quantile: float = 0.99
) -> pd.DataFrame:
    """Customers, order sizes and countries. ``lines`` must hold only what was known then."""
    span = lines.assign(days=(origin - lines["time"]).dt.days)
    orders = (
        span.groupby(["StockCode", "Invoice"], sort=False)
        .agg(units=("Quantity", "sum"), days=("days", "min"), customer=("customer", "first"),
             country=("Country", "first"))
        .reset_index()
    )  # fmt: skip
    year, half, quarter = (orders[orders["days"] < d] for d in (364, 182, 91))
    size = year.groupby("StockCode")["units"]
    out = pd.DataFrame({"order_mean": size.mean(), "order_median": size.median()})
    out["order_max"] = size.max()
    out["orders_13"] = quarter.groupby("StockCode").size() / 13
    out["days_since_sale"] = orders.groupby("StockCode")["days"].min()

    # A bulk order is large for its own product. The limit uses the past year only.
    limit = np.maximum(size.quantile(bulk_quantile), 5 * size.median())
    bulk = year[year["units"] > year["StockCode"].map(limit)]
    per_week = 1 / np.minimum(span.groupby("StockCode")["days"].max() / 7 + 1, 52)
    out["bulk_rate"] = bulk.groupby("StockCode").size() * per_week
    out["bulk_size"] = bulk.groupby("StockCode")["units"].mean()
    out["bulk_share"] = bulk.groupby("StockCode")["units"].sum() / size.sum()
    normal = quarter[~quarter.index.isin(bulk.index)]
    out["regular_mean_13"] = normal.groupby("StockCode")["units"].sum() / 13
    out[["bulk_rate", "bulk_size", "bulk_share", "regular_mean_13"]] = out[
        ["bulk_rate", "bulk_size", "bulk_share", "regular_mean_13"]
    ].fillna(0.0)

    named = half[half["customer"].notna()]
    by = named.groupby(["StockCode", "customer"])["units"].agg(["sum", "size"])
    buyers = by.groupby(level=0)
    out["customers_26"] = buyers.size()
    share = by["sum"] / buyers["sum"].transform("sum")
    out["customer_hhi"] = (share**2).groupby(level=0).sum()
    out["top_customer_share"] = share.groupby(level=0).max()
    out["repeat_share"] = (by["size"] > 1).groupby(level=0).mean()
    out["orders_per_customer"] = buyers["size"].mean()
    out["units_per_customer"] = buyers["sum"].mean()
    recent = quarter[quarter["customer"].notna()][["StockCode", "customer"]].drop_duplicates()
    earlier = named[named["days"] >= 91][["StockCode", "customer"]].drop_duplicates()
    back = earlier.merge(recent, how="left", indicator=True)
    out["retention"] = back["_merge"].eq("both").groupby(back["StockCode"]).mean()
    out["customers_13"] = recent.groupby("StockCode").size()
    top = share.groupby(level=0).idxmax()
    last = named.groupby(["StockCode", "customer"])["days"].min()
    out["days_since_top_customer"] = pd.Series(last.reindex(top.to_list()).to_numpy(), top.index)
    seen = year[year["customer"].notna()].sort_values(["StockCode", "customer", "days"])
    gap = seen.groupby(["StockCode", "customer"])["days"].diff()
    out["reorder_days"] = gap[gap > 0].groupby(seen["StockCode"]).median()

    uk = half["country"].eq("United Kingdom")
    out["uk_share"] = half["units"].where(uk, 0).groupby(half["StockCode"]).sum()
    out["uk_share"] /= half.groupby("StockCode")["units"].sum()
    out["countries"] = half.groupby("StockCode")["country"].nunique()
    abroad = orders[~orders["country"].eq("United Kingdom")]
    new = abroad[abroad["days"] < 91].groupby("country")["units"].sum()
    old = abroad[abroad["days"].between(91, 181)].groupby("country")["units"].sum()
    growth = _ratio(new, old).fillna(1.0)
    weight = abroad[abroad["days"] < 182].groupby(["StockCode", "country"])["units"].sum()
    weight = weight / weight.groupby(level=0).transform("sum")
    pull = weight * weight.index.get_level_values(1).map(growth).fillna(1.0).astype(float)
    out["abroad_trend"] = pull.groupby(level=0).sum()
    return out


FEATURE_GROUPS = {
    "level": [f"mean_{w}" for w in WINDOWS] + ["ewma_fast", "ewma_slow", "median_13", "max_13"],
    "variation": ["std_13", "std_26", "zero_share_13", "zero_share_52", "weeks_since_sale",
                  "interval", "size_cv2"],
    "trend": ["trend_4_13", "trend_13_26", "trend_13_52", "age", "all_trend"],
    "last year": ["last_year_units", "last_year_lift", "year_change", "all_lift", "all_change"],
    "calendar": ["weeks_to_christmas", "closed_days", "season_sin", "season_cos"],
    "price": ["log_price", "price_change", "price_std"],
    "category": ["group_trend", "group_lift"],
    "order size": ["order_mean", "order_median", "order_max", "orders_13", "days_since_sale",
                   "bulk_rate", "bulk_size", "bulk_share", "regular_mean_13"],
    "customers": ["customers_26", "customers_13", "customer_hhi", "top_customer_share",
                  "repeat_share", "orders_per_customer", "units_per_customer", "retention",
                  "days_since_top_customer", "reorder_days"],
    "geography": ["uk_share", "countries", "abroad_trend"],
}  # fmt: skip

# Order sizes did not help on the validation periods, so the model does without them.
MODEL_GROUPS = [group for group in FEATURE_GROUPS if group != "order size"]
WEEKLY_GROUPS = ["level", "variation", "trend", "last year", "calendar", "price", "category"]


def columns(groups: list[str] | None = None) -> list[str]:
    """Names of the features in ``groups`` (default: those of the chosen model)."""
    return [name for group in groups or MODEL_GROUPS for name in FEATURE_GROUPS[group]]
