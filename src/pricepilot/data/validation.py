"""Row-level validation. Bad rows are quarantined and reported, never silently repaired."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field

import pandas as pd

ISSUE_COLUMNS = ["table_name", "rule", "record_key", "observed_value"]

# A quote this many times above or below the product's median is treated as a feed error.
OUTLIER_RATIO = 3.0


@dataclass
class ValidationResult:
    """Accepted rows plus one record for every rejected row."""

    clean: pd.DataFrame
    issues: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=ISSUE_COLUMNS))


def _reject(
    frame: pd.DataFrame, bad: pd.Series, table: str, rule: str, keys: list[str], value: str
) -> tuple[pd.DataFrame, pd.DataFrame]:
    rejected = frame[bad]
    issues = pd.DataFrame(
        {
            "table_name": table,
            "rule": rule,
            "record_key": rejected[keys].astype(str).agg("|".join, axis=1)
            if len(rejected)
            else pd.Series(dtype=str),
            "observed_value": rejected[value].astype(str),
        }
    )
    return frame[~bad], issues


def validate_competitor_prices(
    feed: pd.DataFrame,
    reference: pd.Series | None = None,
    known_products: Collection[int] | None = None,
) -> ValidationResult:
    """Validate a competitor feed.

    Args:
        feed: competitor_id, product_id, observed_date, price.
        reference: Typical market price by product_id. Defaults to the feed's own median, which
            suits a long history but not a single week.
        known_products: Reject quotes for any other product_id.
    """
    keys = ["competitor_id", "product_id", "observed_date"]
    table = "competitor_prices"
    received = feed
    feed = feed.assign(price=pd.to_numeric(feed["price"], errors="coerce"))
    if reference is None:
        reference = feed.loc[feed["price"] > 0].groupby("product_id")["price"].median()
    collected = []
    unknown = pd.Series(False, index=feed.index)
    if known_products is not None:
        unknown = ~feed["product_id"].isin(known_products)
    clean, issues = _reject(feed, unknown, table, "unknown_product", keys, "price")
    collected.append(issues)
    unreadable = clean["price"].isna()
    clean, issues = _reject(clean, unreadable, table, "missing_price", keys, "price")
    collected.append(issues.assign(observed_value=received.loc[issues.index, "price"].astype(str)))
    clean, issues = _reject(clean, clean["price"] <= 0, table, "non_positive_price", keys, "price")
    collected.append(issues)
    clean, issues = _reject(
        clean, clean.duplicated(keys, keep="last"), table, "duplicate_key", keys, "price"
    )
    collected.append(issues)
    ratio = clean["price"] / clean["product_id"].map(reference)
    outlier = (ratio > OUTLIER_RATIO) | (ratio < 1 / OUTLIER_RATIO)
    clean, issues = _reject(clean, outlier, table, "implausible_price", keys, "price")
    collected.append(issues)
    return ValidationResult(clean, pd.concat(collected, ignore_index=True))


def validate_transaction_items(items: pd.DataFrame) -> ValidationResult:
    """Reject lines the database constraints would refuse, with a reason for each."""
    rules = {
        "non_positive_quantity": items["quantity"] <= 0,
        "net_above_list": items["unit_price"] > items["list_price"],
        "non_positive_price": items["unit_price"] <= 0,
        "non_positive_cost": items["unit_cost"] <= 0,
    }
    clean, collected = items, []
    for rule, bad in rules.items():
        clean, issues = _reject(
            clean, bad.reindex(clean.index), "transaction_items", rule, ["line_id"], "unit_price"
        )
        collected.append(issues)
    return ValidationResult(clean, pd.concat(collected, ignore_index=True))
