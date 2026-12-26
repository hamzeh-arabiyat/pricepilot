"""Interval of the average elasticity from resampling whole suppliers.

Clustering by product understates the uncertainty: a cost shock hits every product of a supplier
together, and the first stage is itself an estimate. Each draw therefore picks suppliers with
replacement and repeats both estimation stages.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from pricepilot.econometrics.elasticity import NO_EVIDENCE, fit_average_elasticity
from pricepilot.parallel import worker_pool

DRAWS = 200
_COLUMNS = [
    "product_id", "region_id", "category_id", "week_start", "units", "usable",
    "log_price", "log_list_price", "log_competitor", "promo", "log_cost", "log_cost_lag",
]  # fmt: skip
_suppliers: list[pd.DataFrame] = []


def _init(suppliers: list[pd.DataFrame]) -> None:
    _suppliers[:] = suppliers


def _draw(seed: int) -> float:
    chosen = np.random.default_rng(seed).integers(0, len(_suppliers), len(_suppliers))
    # A supplier drawn twice counts as two suppliers, so its products need new ids.
    parts = [
        _suppliers[i].assign(product_id=_suppliers[i]["product_id"] + 10_000_000 * copy)
        for copy, i in enumerate(chosen)
    ]
    with threadpool_limits(1):
        return fit_average_elasticity(pd.concat(parts, ignore_index=True))


def supplier_bootstrap(panel: pd.DataFrame, draws: int = DRAWS, workers: int = 1) -> dict[str, Any]:
    """Standard error and 95% percentile interval of the preferred average elasticity."""
    suppliers = [group[_COLUMNS] for _, group in panel.groupby("supplier_id")]
    if workers == 1:
        _init(suppliers)
        estimates = [_draw(seed) for seed in range(draws)]
    else:
        with worker_pool(workers, initializer=_init, initargs=(suppliers,)) as pool:
            estimates = list(pool.map(_draw, range(draws)))
    estimates = [e for e in estimates if np.isfinite(e)]  # draws without any cost change
    if len(estimates) < draws / 2:
        return {"std_error": NO_EVIDENCE, "ci_low": None, "ci_high": None,
                "suppliers": len(suppliers), "draws": len(estimates)}  # fmt: skip
    low, high = np.quantile(estimates, [0.025, 0.975])
    return {
        "std_error": float(np.std(estimates, ddof=1)),
        "ci_low": float(low),
        "ci_high": float(high),
        "suppliers": len(suppliers),
        "draws": len(estimates),
    }
