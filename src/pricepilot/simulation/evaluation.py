"""Score the econometrics against the hidden truth. Evaluation only; nothing feeds back."""

from __future__ import annotations

import numpy as np
import pandas as pd

from pricepilot.simulation.market import Market, expected_demand


def score_elasticities(products: pd.DataFrame, market: Market) -> dict[str, float]:
    """Compare raw and shrunk product estimates with the true elasticities."""
    truth = pd.Series(market.elasticity, index=market.products["product_id"])
    actual = products["product_id"].map(truth).to_numpy()
    raw, final = products["raw_elasticity"].to_numpy(), products["elasticity"].to_numpy()
    covered = (products["ci_low"] <= actual) & (actual <= products["ci_high"])
    scores = {
        "true_mean": float(actual.mean()),
        "estimated_mean": float(final.mean()),
        "bias": float((final - actual).mean()),
        "rmse_raw": float(np.sqrt(np.nanmean((raw - actual) ** 2))),
        "rmse_shrunk": float(np.sqrt(((final - actual) ** 2).mean())),
        "correlation": float(np.corrcoef(final, actual)[0, 1]),
        "ci95_coverage": float(covered.mean()),
    }
    for label, group in products.assign(error=final - actual).groupby("reliability"):
        scores[f"rmse_{label}_reliability"] = float(np.sqrt((group["error"] ** 2).mean()))
    return scores


def score_specifications(specifications: pd.DataFrame, market: Market) -> pd.DataFrame:
    """Add the sales-weighted true elasticity each pooled specification should recover."""
    weight = market.sales.sum(axis=(1, 2))
    target = float((market.elasticity * weight).sum() / weight.sum())
    return specifications.assign(true_elasticity=target, bias=specifications["elasticity"] - target)


def forecast_noise_floor(market: Market, last_weeks: int) -> dict[str, float]:
    """WAPE of an oracle that knows true mean demand: the best any forecast could achieve.

    Reported beside model accuracy so a weekly SKU-region WAPE is read against irreducible
    noise and not against zero. In-stock weeks only, matching the model evaluation.
    """
    window = slice(market.config.n_weeks - last_weeks, None)
    mean = expected_demand(
        market,
        market.net_price[:, window],
        market.competitor_mean[:, window],
        market.promo_discount[:, window] > 0,
        window,
    )
    in_stock = (market.on_hand_end[:, :, window] > 0) & market.launched[:, None, window]
    sales = market.sales[:, :, window]
    weekly = np.abs(mean - sales)[in_stock].sum() / sales[in_stock].sum()
    blocks = np.arange(last_weeks) // 4

    def total(values: np.ndarray) -> np.ndarray:
        by_week = (values * in_stock).sum(axis=1)
        return np.stack([by_week[:, blocks == b].sum(axis=1) for b in np.unique(blocks)])

    four_week = np.abs(total(mean) - total(sales)).sum() / total(sales).sum()
    return {"weekly_sku_region_wape": float(weekly), "four_week_product_wape": float(four_week)}
