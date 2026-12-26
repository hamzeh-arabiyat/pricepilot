"""Score the econometrics against the hidden truth. Evaluation only; nothing feeds back."""

from __future__ import annotations

import numpy as np
import pandas as pd

from pricepilot.simulation.market import Market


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
