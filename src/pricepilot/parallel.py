"""Worker processes shared by the backtest and the bootstrap."""

from __future__ import annotations

import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor


def default_workers() -> int:
    """Leave two cores free, and never start more than eight processes."""
    return max(1, min(8, (os.cpu_count() or 2) - 2))


def worker_pool(workers: int, **options) -> ProcessPoolExecutor:
    """Workers that start as fresh processes on every platform.

    Linux copies the running process by default. The numerical libraries already have threads
    running by then, and a copied process can wait forever for a lock one of them held.
    """
    return ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"), **options)
