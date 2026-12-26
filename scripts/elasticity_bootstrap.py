"""Reproduce the interval of the average elasticity by resampling suppliers.

Training stores the same interval. This script repeats it on a built database and saves it as a
CSV, optionally with more draws.

    python scripts/elasticity_bootstrap.py --draws 200
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from pricepilot.database.connection import get_engine
from pricepilot.econometrics.bootstrap import DRAWS, supplier_bootstrap
from pricepilot.econometrics.elasticity import fit_average_elasticity
from pricepilot.econometrics.panel import load_panel
from pricepilot.parallel import default_workers

OUTPUT = Path("docs/results/elasticity_bootstrap.csv")


def main() -> None:
    """Resample suppliers, refit and save the resulting interval."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--draws", type=int, default=DRAWS)
    parser.add_argument("--workers", type=int, default=default_workers())
    args = parser.parse_args()

    panel = load_panel(get_engine())
    interval = supplier_bootstrap(panel, args.draws, args.workers)
    result = pd.DataFrame([{"estimate": fit_average_elasticity(panel), **interval}])
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(OUTPUT, index=False, float_format="%.4f", lineterminator="\n")
    print(result.to_string(index=False))


if __name__ == "__main__":
    main()
