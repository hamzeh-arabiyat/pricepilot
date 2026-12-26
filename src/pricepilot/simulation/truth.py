"""Persistence for the hidden ground truth.

The truth lives in its own directory, never in PostgreSQL, so no feature query can reach it.
"""

from __future__ import annotations

import pickle
from pathlib import Path

from pricepilot.simulation.market import Market

_FILE = "market_truth.pkl"


def save_truth(market: Market, directory: Path) -> Path:
    """Write the complete simulator state."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / _FILE
    path.write_bytes(pickle.dumps(market, protocol=pickle.HIGHEST_PROTOCOL))
    (directory / "README.txt").write_text(
        "Hidden simulator ground truth. Used only for evaluation, never for training,\n"
        "forecasting or optimization. Generated locally; safe to delete and rebuild.\n",
        encoding="utf-8",
    )
    return path


def load_truth(directory: Path) -> Market:
    """Load simulator state written by :func:`save_truth` on this machine."""
    path = directory / _FILE
    if not path.exists():
        raise FileNotFoundError(f"{path} not found; run `pricepilot generate` first")
    return pickle.loads(path.read_bytes())
