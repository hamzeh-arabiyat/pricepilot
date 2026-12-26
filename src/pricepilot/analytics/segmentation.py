"""Product segmentation: profitability x volume x price sensitivity.

Three yes/no questions put each product in one of eight segments, and each segment has a default
pricing posture. The segment guides attention. The optimizer sets the actual price.
"""

from __future__ import annotations

import pandas as pd

from pricepilot.services.store import Store

# (high margin, high volume, price sensitive) -> (segment, posture)
SEGMENTS: dict[tuple[bool, bool, bool], tuple[str, str]] = {
    (True, True, False): ("Profit core", "Test selective increases and protect availability"),
    (True, True, True): ("Traffic driver", "Hold a competitive price and avoid deep discounts"),
    (True, False, False): ("Specialty", "Price to value and expect few competitor comparisons"),
    (True, False, True): ("Growth candidate", "Test targeted decreases to win volume"),
    (False, True, False): ("Margin repair", "Raise price or renegotiate supplier cost"),
    (False, True, True): ("Battleground", "Hold price near the market and work on cost"),
    (False, False, False): (
        "Long-tail harvest",
        "Raise price in steps, little volume at risk",
    ),
    (False, False, True): ("Rationalize", "Review whether the product earns its shelf space"),
}


def segment_products(store: Store) -> pd.DataFrame:
    """One row per product with its three traits, segment and default posture.

    Margin and sensitivity split at the catalogue median. Volume splits at the category median,
    because filters and batteries sell at very different rates.
    """
    snapshot = store.load("product_snapshot")
    elasticity = store.load("elasticities")[["product_id", "elasticity", "reliability"]]
    frame = snapshot.merge(elasticity, on="product_id")
    frame["units_13w"] = frame["units_13w"].fillna(0)
    frame["contribution_margin_pct"] = (
        frame["contribution_13w"] / frame["revenue_13w"].where(frame["revenue_13w"] > 0)
    ).fillna(0.0)
    frame["high_margin"] = (
        frame["contribution_margin_pct"] >= frame["contribution_margin_pct"].median()
    )
    typical_volume = frame.groupby("category_name")["units_13w"].transform("median")
    frame["high_volume"] = frame["units_13w"] >= typical_volume
    frame["price_sensitive"] = frame["elasticity"] <= frame["elasticity"].median()
    keys = list(
        zip(frame["high_margin"], frame["high_volume"], frame["price_sensitive"], strict=True)
    )
    frame["segment"] = [SEGMENTS[k][0] for k in keys]
    frame["posture"] = [SEGMENTS[k][1] for k in keys]
    return frame[
        [
            "product_id",
            "sku",
            "product_name",
            "category_name",
            "revenue_13w",
            "contribution_13w",
            "units_13w",
            "contribution_margin_pct",
            "elasticity",
            "reliability",
            "high_margin",
            "high_volume",
            "price_sensitive",
            "segment",
            "posture",
        ]
    ]


def segment_summary(segments: pd.DataFrame) -> pd.DataFrame:
    """Products, revenue and contribution by segment, largest contribution first."""
    summary = segments.groupby(["segment", "posture"], as_index=False).agg(
        products=("product_id", "size"),
        revenue=("revenue_13w", "sum"),
        contribution=("contribution_13w", "sum"),
        median_elasticity=("elasticity", "median"),
    )
    return summary.sort_values("contribution", ascending=False, ignore_index=True)
