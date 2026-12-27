"""Exponential smoothing and the Croston family, computed for all products at once."""

from __future__ import annotations

import numpy as np

HORIZON = 4


def smoothing(units: np.ndarray, alpha: float) -> np.ndarray:
    """Simple exponential smoothing. The first level is the average of the first eight weeks."""
    level = units[:, :8].mean(1)
    for week in range(8, units.shape[1]):
        level = level + alpha * (units[:, week] - level)
    return level * HORIZON


def _croston(units: np.ndarray, alpha: float) -> tuple[np.ndarray, np.ndarray]:
    size = np.array([row[row > 0][:4].mean() if (row > 0).any() else 0.0 for row in units])
    gap = np.maximum(units.shape[1] / np.maximum((units > 0).sum(1), 1), 1.0)
    since = np.ones(len(units))
    for week in range(units.shape[1]):
        sold = units[:, week] > 0
        size = np.where(sold, size + alpha * (units[:, week] - size), size)
        gap = np.where(sold, gap + alpha * (since - gap), gap)
        since = np.where(sold, 1.0, since + 1.0)
    return size, gap


def croston(units: np.ndarray, alpha: float) -> np.ndarray:
    """Average size of a sale over the average gap between sales."""
    size, gap = _croston(units, alpha)
    return size / gap * HORIZON


def sba(units: np.ndarray, alpha: float) -> np.ndarray:
    """Croston with the bias correction of Syntetos and Boylan."""
    return croston(units, alpha) * (1 - alpha / 2)


def tsb(units: np.ndarray, alpha: float, beta: float) -> np.ndarray:
    """Teunter, Syntetos and Babai: the chance of a sale also falls while nothing sells."""
    size = np.array([row[row > 0][:4].mean() if (row > 0).any() else 0.0 for row in units])
    chance = (units > 0).mean(1)
    for week in range(units.shape[1]):
        sold = units[:, week] > 0
        chance = chance + beta * (sold - chance)
        size = np.where(sold, size + alpha * (units[:, week] - size), size)
    return size * chance * HORIZON
