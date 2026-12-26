"""How demand responds to a hypothetical price.

The forecast supplies the LEVEL of demand at today's price; the elasticity supplies the SLOPE.
Asking the forecasting model itself "what if price were 8% higher?" would read a correlation
as a causal effect.
"""

from __future__ import annotations

import numpy as np

MAX_ELASTICITY = -0.05  # demand draws may never slope upwards


def expected_units(
    base_units: np.ndarray, price_ratio: np.ndarray, elasticity: np.ndarray
) -> np.ndarray:
    """Constant-elasticity demand: ``base * ratio ** elasticity``."""
    return base_units * price_ratio**elasticity


def draw_parameters(
    elasticity: np.ndarray,
    std_error: np.ndarray,
    demand_error: np.ndarray,
    n_draws: int,
    seed: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Joint draws (products x draws) of elasticity and a mean-one demand-level multiplier.

    Antithetic pairs halve the Monte Carlo noise for free.
    """
    rng = np.random.default_rng(seed)
    half = (n_draws + 1) // 2
    z = rng.standard_normal((2, len(elasticity), half))
    z = np.concatenate([z, -z], axis=2)[:, :, :n_draws]
    slopes = np.minimum(elasticity[:, None] + std_error[:, None] * z[0], MAX_ELASTICITY)
    level = np.exp(demand_error[:, None] * z[1] - 0.5 * demand_error[:, None] ** 2)
    return slopes, level
