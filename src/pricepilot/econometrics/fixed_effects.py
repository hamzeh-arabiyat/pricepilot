"""OLS and Poisson regression with high-dimensional fixed effects.

With thousands of product-region and category-region-week effects, dummy variables do not fit in
memory. Following Frisch-Waugh-Lovell, the effects are swept out by alternating projections
(repeated weighted demeaning) and the few slopes of interest are estimated on what remains.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats


@dataclass(frozen=True)
class RegressionResult:
    """Slopes, cluster-robust covariance and fitted quantities of one regression."""

    names: tuple[str, ...]
    coefficients: np.ndarray
    covariance: np.ndarray
    n_obs: int
    n_clusters: int
    linear_predictor: np.ndarray  # includes the absorbed effects
    residuals: np.ndarray
    pearson_dispersion: float
    r_squared: float
    converged: bool

    def __getitem__(self, name: str) -> float:
        return float(self.coefficients[self.names.index(name)])

    def std_error(self, name: str) -> float:
        k = self.names.index(name)
        return float(np.sqrt(self.covariance[k, k]))

    def table(self, level: float = 0.95) -> pd.DataFrame:
        """Coefficient table with cluster-robust t statistics."""
        se = np.sqrt(np.diag(self.covariance))
        df = max(self.n_clusters - 1, 1)
        t = self.coefficients / se
        width = stats.t.ppf(0.5 + level / 2, df) * se
        return pd.DataFrame(
            {
                "term": self.names,
                "estimate": self.coefficients,
                "std_error": se,
                "t": t,
                "p_value": 2 * stats.t.sf(np.abs(t), df),
                "ci_low": self.coefficients - width,
                "ci_high": self.coefficients + width,
            }
        )


def _codes(groups: Sequence[np.ndarray]) -> list[np.ndarray]:
    return [np.unique(g, return_inverse=True)[1] for g in groups]


def demean(
    values: np.ndarray,
    groups: Sequence[np.ndarray],
    weights: np.ndarray,
    tol: float = 1e-8,
    max_iter: int = 500,
) -> np.ndarray:
    """Remove weighted group means for every grouping by alternating projections."""
    out = np.array(values, dtype=float, copy=True)
    totals = [np.bincount(g, weights=weights) for g in groups]
    scale = out.std(axis=0) + 1e-12
    for _ in range(max_iter):
        largest_step = 0.0
        for g, total in zip(groups, totals, strict=True):
            for k in range(out.shape[1]):
                mean = np.bincount(g, weights=weights * out[:, k]) / total
                out[:, k] -= mean[g]
                largest_step = max(largest_step, np.abs(mean).max() / scale[k])
        if largest_step < tol or len(groups) == 1:
            break
    return out


def _sandwich(
    x: np.ndarray, score_residual: np.ndarray, bread: np.ndarray, clusters: np.ndarray
) -> tuple[np.ndarray, int]:
    codes = np.unique(clusters, return_inverse=True)[1]
    n_clusters = int(codes.max()) + 1
    scores = np.column_stack(
        [np.bincount(codes, weights=x[:, k] * score_residual) for k in range(x.shape[1])]
    )
    correction = n_clusters / max(n_clusters - 1, 1)
    return correction * bread @ (scores.T @ scores) @ bread, n_clusters


def ols(
    y: np.ndarray,
    x: np.ndarray,
    names: Sequence[str],
    groups: Sequence[np.ndarray],
    clusters: np.ndarray,
) -> RegressionResult:
    """Linear regression with absorbed fixed effects and cluster-robust errors."""
    y, x = np.asarray(y, dtype=float), np.asarray(x, dtype=float)
    swept = demean(np.column_stack([y, x]), _codes(groups), np.ones(len(y)))
    y_dm, x_dm = swept[:, 0], swept[:, 1:]
    bread = np.linalg.inv(x_dm.T @ x_dm)
    beta = bread @ (x_dm.T @ y_dm)
    resid = y_dm - x_dm @ beta
    covariance, n_clusters = _sandwich(x_dm, resid, bread, clusters)
    return RegressionResult(
        names=tuple(names),
        coefficients=beta,
        covariance=covariance,
        n_obs=len(y),
        n_clusters=n_clusters,
        linear_predictor=y - resid,
        residuals=resid,
        pearson_dispersion=float("nan"),
        r_squared=1 - float(resid @ resid) / float(((y - y.mean()) ** 2).sum()),
        converged=True,
    )


def poisson(
    y: np.ndarray,
    x: np.ndarray,
    names: Sequence[str],
    groups: Sequence[np.ndarray],
    clusters: np.ndarray,
    tol: float = 1e-7,
    max_iter: int = 60,
) -> RegressionResult:
    """Poisson pseudo-maximum likelihood (PPML) with absorbed fixed effects.

    PPML is consistent whenever the conditional mean is right. It does not need the counts to be
    Poisson, keeps zero-sales weeks, and robust errors handle the overdispersion.

    Every group must contain at least one positive count; see :func:`drop_all_zero_groups`.
    """
    y, x = np.asarray(y, dtype=float), np.asarray(x, dtype=float)
    codes = _codes(groups)
    mu = (y + y.mean()) / 2
    eta = np.log(mu)
    beta = np.zeros(x.shape[1])
    converged = False
    x_dm, bread = x, np.eye(x.shape[1])
    for iteration in range(max_iter):
        working = eta + (y - mu) / mu
        precision = 1e-8 if iteration > 3 else 1e-5
        swept = demean(np.column_stack([working, x]), codes, mu, tol=precision)
        z_dm, x_dm = swept[:, 0], swept[:, 1:]
        weighted = x_dm * mu[:, None]
        bread = np.linalg.inv(weighted.T @ x_dm)
        new_beta = bread @ (weighted.T @ z_dm)
        eta = np.clip(working - (z_dm - x_dm @ new_beta), -25, 25)
        mu = np.exp(eta)
        if np.abs(new_beta - beta).max() < tol and iteration > 3:
            converged, beta = True, new_beta
            break
        beta = new_beta
    covariance, n_clusters = _sandwich(x_dm, y - mu, bread, clusters)
    n_effects = sum(int(c.max()) for c in codes) + 1
    with np.errstate(divide="ignore", invalid="ignore"):
        deviance = 2 * np.sum(np.where(y > 0, y * np.log(y / mu), 0) - (y - mu))
        null = 2 * np.sum(np.where(y > 0, y * np.log(y / y.mean()), 0))
    return RegressionResult(
        names=tuple(names),
        coefficients=beta,
        covariance=covariance,
        n_obs=len(y),
        n_clusters=n_clusters,
        linear_predictor=eta,
        residuals=y - mu,
        pearson_dispersion=float(
            ((y - mu) ** 2 / mu).sum() / max(len(y) - x.shape[1] - n_effects, 1)
        ),
        r_squared=1 - deviance / null,
        converged=converged,
    )


def drop_all_zero_groups(y: np.ndarray, groups: Sequence[np.ndarray]) -> np.ndarray:
    """Mask out groups whose counts are all zero; their fixed effect would be minus infinity."""
    keep = np.ones(len(y), dtype=bool)
    codes = _codes(groups)
    while True:
        before = keep.sum()
        for g in codes:
            keep &= np.bincount(g, weights=y * keep, minlength=g.max() + 1)[g] > 0
        if keep.sum() == before:
            return keep
