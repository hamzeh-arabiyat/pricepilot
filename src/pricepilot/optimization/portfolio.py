"""Joint price selection when products compete for shared limits."""

from __future__ import annotations

import numpy as np
from scipy import sparse
from scipy.optimize import Bounds, LinearConstraint, milp


class InfeasiblePortfolioError(ValueError):
    """No combination of allowed prices satisfies the portfolio limits."""


def select_portfolio(
    gain: np.ndarray,
    units: np.ndarray,
    allowed: np.ndarray,
    max_changes: int | None = None,
    min_units: float | None = None,
) -> np.ndarray:
    """Choose one candidate per product to maximize total gain under shared limits.

    This is a multiple-choice knapsack. Without a binding shared limit it separates into one
    independent choice per product. A volume floor alone is solved by pricing volume with a
    Lagrange multiplier (at most one product away from optimal, and fast); a limit on the number
    of changes needs the integer program.

    Args:
        gain: Risk-adjusted gain, products x candidates. Column 0 is "keep the current price".
        units: Expected units, same shape.
        allowed: Whether each candidate satisfies the product-level constraints.
        max_changes: Limit on the number of prices changed.
        min_units: Floor on total expected units.

    Returns:
        Index of the chosen candidate for each product.
    """
    n, k = gain.shape
    masked = np.where(allowed, gain, -np.inf)
    choice = masked.argmax(axis=1)
    rows = np.arange(n)
    changes_ok = max_changes is None or (choice != 0).sum() <= max_changes
    units_ok = min_units is None or units[rows, choice].sum() >= min_units - 1e-9
    if changes_ok and units_ok:
        return choice

    if max_changes is None and min_units is not None:
        return _volume_floor(masked, units, min_units)

    index = np.flatnonzero(allowed.ravel())
    product, candidate = np.unravel_index(index, (n, k))
    ones = np.ones(len(index))
    pick_one = sparse.csr_matrix((ones, (product, np.arange(len(index)))), shape=(n, len(index)))
    constraints = [LinearConstraint(pick_one, 1, 1)]
    if max_changes is not None:
        constraints.append(LinearConstraint((candidate != 0).astype(float), 0, max_changes))
    if min_units is not None:
        constraints.append(LinearConstraint(units[product, candidate], min_units, np.inf))
    solution = milp(
        c=-gain[product, candidate],
        constraints=constraints,
        integrality=ones,
        bounds=Bounds(0, 1),
        options={"mip_rel_gap": 1e-4, "time_limit": 30},
    )
    if solution.x is None:
        raise InfeasiblePortfolioError(
            "Portfolio limits cannot be met within the product-level price constraints"
        )
    picked = np.flatnonzero(solution.x > 0.5)
    choice = np.zeros(n, dtype=int)
    choice[product[picked]] = candidate[picked]
    return choice


def _volume_floor(masked_gain: np.ndarray, units: np.ndarray, min_units: float) -> np.ndarray:
    """Bisect on the dollar value of one extra unit until the volume floor is just met."""
    rows = np.arange(len(units))

    def choose(multiplier: float) -> np.ndarray:
        return (masked_gain + multiplier * units).argmax(axis=1)

    low, high = 0.0, 1.0
    while units[rows, choose(high)].sum() < min_units:
        high *= 4
        if high > 1e7:
            raise InfeasiblePortfolioError(
                "Portfolio limits cannot be met within the product-level price constraints"
            )
    for _ in range(40):
        mid = (low + high) / 2
        low, high = (low, mid) if units[rows, choose(mid)].sum() >= min_units else (mid, high)
    return choose(high)
