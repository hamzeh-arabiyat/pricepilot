"""Check the elasticity interval by resampling whole suppliers through both estimation stages.

The interval in the tables clusters by product and takes the first stage as given. Cost shocks
arrive by supplier and the first stage is itself an estimate, so that interval is too narrow. This
script repeats both stages on resampled suppliers. It needs a built database and takes about three
minutes at full scale.

    python scripts/elasticity_bootstrap.py --draws 200
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from pricepilot.database.connection import get_engine
from pricepilot.database.queries import read_sql
from pricepilot.econometrics import elasticity as model
from pricepilot.econometrics.panel import load_panel
from pricepilot.simulation.backtest import worker_pool

OUTPUT = Path("docs/results/elasticity_bootstrap.csv")
TERMS = ["log_price", *model.CONTROLS, "price_residual"]
_panels: list[pd.DataFrame] = []


def _init(panels: list[pd.DataFrame]) -> None:
    _panels.extend(panels)


def pooled_elasticity(panel: pd.DataFrame) -> float:
    """Both stages of the preferred specification, for all products together."""
    residual, _, _ = model.fit_first_stage(panel)
    keys = pd.MultiIndex.from_frame(panel[["product_id", "week_start"]])
    data = panel.assign(price_residual=residual.reindex(keys).to_numpy())
    data = data[data["usable"]]
    keep = model.drop_all_zero_groups(data["units"].to_numpy(dtype=float), model._region_week(data))
    data = data[keep]
    fit = model.poisson(
        data["units"], data[TERMS], TERMS, model._region_week(data), data["product_id"].to_numpy()
    )
    return float(fit["log_price"])


def _draw(seed: int) -> float:
    chosen = np.random.default_rng(seed).integers(0, len(_panels), len(_panels))
    # A supplier drawn twice counts as two suppliers, so its products need new ids.
    parts = [
        _panels[i].assign(product_id=_panels[i]["product_id"] + 100_000 * copy)
        for copy, i in enumerate(chosen)
    ]
    with threadpool_limits(1):
        return pooled_elasticity(pd.concat(parts, ignore_index=True))


def main() -> None:
    """Resample suppliers, refit and save the resulting interval."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--draws", type=int, default=200)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    engine = get_engine()
    panel = load_panel(engine)
    owner = read_sql(engine, "SELECT product_id, supplier_id FROM products").set_index("product_id")
    panels = [g for _, g in panel.groupby(panel["product_id"].map(owner["supplier_id"]))]
    with worker_pool(args.workers, initializer=_init, initargs=(panels,)) as pool:
        draws = np.array(list(pool.map(_draw, range(args.draws))))
    low, high = np.quantile(draws, [0.025, 0.975])
    result = pd.DataFrame(
        {
            "estimate": [pooled_elasticity(panel)],
            "std_error": draws.std(ddof=1),
            "ci_low": low,
            "ci_high": high,
            "suppliers": len(panels),
            "draws": args.draws,
        }
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(OUTPUT, index=False, float_format="%.4f", lineterminator="\n")
    print(result.to_string(index=False))


if __name__ == "__main__":
    main()
