"""Product-level price elasticities from a hierarchical, instrumented Poisson model.

1. First stage: explain list price with landed cost (the instrument) and controls. The residual
   carries whatever made management move price for reasons we cannot see.
2. Category model: PPML of units on price (one slope per category), competitor price, promotion
   and the first-stage residual (a control function), with product-region and
   category-region-week effects. The controls share one coefficient across categories because a
   single category has too few products to pin them down.
3. Product model: hold the controls fixed and re-estimate each product's own price slope.
4. Partial pooling: shrink noisy product slopes towards their category mean. Uncertainty in the
   shared controls moves every product together, so it is added back to each interval.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats

from pricepilot.econometrics.fixed_effects import (
    RegressionResult,
    drop_all_zero_groups,
    ols,
    poisson,
)

logger = logging.getLogger(__name__)

CONTROLS = ["log_competitor", "promo"]
MIN_WEEKS = 26
MIN_PRICE_VARIATION = 0.03
CLUSTER_WEEKS = 6
_Z95 = stats.norm.ppf(0.975)


@dataclass(frozen=True)
class ElasticityResults:
    """Everything an economist would ask to see."""

    products: pd.DataFrame
    categories: pd.DataFrame
    controls: pd.DataFrame
    specifications: pd.DataFrame
    diagnostics: dict[str, float]


def _region_week(frame: pd.DataFrame) -> list[np.ndarray]:
    """Fixed effects: product-region level, and category-region-week shocks and seasonality."""
    week = frame["week_start"].astype("int64").to_numpy()
    return [
        frame["product_id"].to_numpy() * 100 + frame["region_id"].to_numpy(),
        pd.factorize(
            pd.MultiIndex.from_arrays([frame["category_id"], frame["region_id"], week]), sort=False
        )[0],
    ]


def fit_first_stage(panel: pd.DataFrame) -> tuple[pd.Series, RegressionResult, float]:
    """Regress list price on cost instruments; returns residuals, the fit and the partial F."""
    weekly = panel.drop_duplicates(["product_id", "week_start"])
    groups = [
        weekly["product_id"].to_numpy(),
        weekly.groupby(["category_id", "week_start"]).ngroup().to_numpy(),
    ]
    names = ["log_cost", "log_cost_lag", *CONTROLS]
    fit = ols(
        weekly["log_list_price"], weekly[names], names, groups, weekly["product_id"].to_numpy()
    )
    block = fit.covariance[:2, :2]
    f_statistic = float(fit.coefficients[:2] @ np.linalg.solve(block, fit.coefficients[:2]) / 2)
    index = pd.MultiIndex.from_frame(weekly[["product_id", "week_start"]])
    return pd.Series(fit.residuals, index=index), fit, f_statistic


def _fit_poisson(sample: pd.DataFrame, names: list[str]) -> tuple[pd.DataFrame, RegressionResult]:
    keep = drop_all_zero_groups(sample["units"].to_numpy(dtype=float), _region_week(sample))
    sample = sample[keep]
    fit = poisson(
        sample["units"], sample[names], names, _region_week(sample), sample["product_id"].to_numpy()
    )
    return sample, fit


def _with_price_residual(panel: pd.DataFrame, residuals: pd.Series) -> pd.DataFrame:
    keys = pd.MultiIndex.from_frame(panel[["product_id", "week_start"]])
    return panel.assign(price_residual=residuals.reindex(keys).to_numpy())


def fit_average_elasticity(panel: pd.DataFrame) -> float:
    """Both stages of the preferred specification, with one price slope for all products."""
    panel = _with_price_residual(panel, fit_first_stage(panel)[0])
    names = ["log_price", *CONTROLS, "price_residual"]
    return float(_fit_poisson(panel[panel["usable"]], names)[1]["log_price"])


def compare_specifications(panel: pd.DataFrame) -> pd.DataFrame:
    """Pooled elasticity under progressively better specifications."""
    sample = panel[panel["usable"]]
    positive = sample[sample["units"] > 0]
    log_units = np.log(positive["units"].to_numpy(dtype=float))
    clusters = positive["product_id"].to_numpy()
    controls = ["log_price", *CONTROLS]
    fits = {
        "1. Log-log OLS, no controls": ols(
            log_units,
            positive[["log_price"]],
            ["log_price"],
            [positive["region_id"].to_numpy()],
            clusters,
        ),
        "2. Log-log OLS, fixed effects and controls": ols(
            log_units, positive[controls], controls, _region_week(positive), clusters
        ),
        "3. Poisson (keeps zero weeks)": _fit_poisson(sample, controls)[1],
        "4. Poisson + cost instrument (preferred)": _fit_poisson(
            sample, [*controls, "price_residual"]
        )[1],
    }
    rows = []
    for name, fit in fits.items():
        row = fit.table().iloc[0]
        rows.append(
            {
                "specification": name,
                "elasticity": row["estimate"],
                "std_error": row["std_error"],
                "ci_low": row["ci_low"],
                "ci_high": row["ci_high"],
                "p_value": row["p_value"],
                "n_obs": fit.n_obs,
                "clusters": fit.n_clusters,
                "fit": fit.r_squared,
                "dispersion": fit.pearson_dispersion,
            }
        )
    return pd.DataFrame(rows)


def _product_slopes(sample: pd.DataFrame, offset: np.ndarray, start: np.ndarray) -> pd.DataFrame:
    """Poisson slope per product with region intercepts profiled out, vectorised over products.

    Standard errors are clustered on blocks of weeks, because a demand shock lasts several weeks
    and hits all regions at once.
    """
    product, ids = pd.factorize(sample["product_id"], sort=True)
    cell = pd.factorize(sample["product_id"] * 100 + sample["region_id"], sort=False)[0]
    y = sample["units"].to_numpy(dtype=float)
    x = sample["log_price"].to_numpy()
    cell_total = np.bincount(cell, weights=y)
    beta = start.copy()

    def state(slope: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        raw = np.exp(offset + slope[product] * x)
        mu = raw * (cell_total / np.bincount(cell, weights=raw))[cell]
        centred = x - (np.bincount(cell, weights=mu * x) / np.bincount(cell, weights=mu))[cell]
        return mu, centred

    for _ in range(50):
        mu, centred = state(beta)
        information = np.bincount(product, weights=mu * centred**2) + 1e-9
        step = np.bincount(product, weights=(y - mu) * centred) / information
        beta = beta + np.clip(step, -1.0, 1.0)
        if np.abs(step).max() < 1e-6:
            break
    mu, centred = state(beta)
    information = np.bincount(product, weights=mu * centred**2) + 1e-9
    week = (sample["week_start"] - sample["week_start"].min()).dt.days.to_numpy() // 7
    block = pd.factorize(product * 1000 + week // CLUSTER_WEEKS, sort=True)[0]
    block_score = np.bincount(block, weights=(y - mu) * centred)
    block_product = np.bincount(block, weights=product) / np.bincount(block)
    block_product = np.round(block_product).astype(int)
    n_blocks = np.bincount(block_product, minlength=len(ids))
    meat = np.bincount(block_product, weights=block_score**2, minlength=len(ids))
    dispersion = np.bincount(product, weights=(y - mu) ** 2 / mu) / np.bincount(product)
    robust = meat * n_blocks / np.maximum(n_blocks - 1, 1) / information**2
    # With few blocks the sandwich can be far too small by chance; the quasi-Poisson variance
    # is a floor that ignores serial correlation.
    model_based = np.maximum(dispersion, 1.0) / information
    return pd.DataFrame(
        {
            "product_id": ids,
            "raw_elasticity": beta,
            "raw_std_error": np.sqrt(np.maximum(robust, model_based)),
        }
    )


def _residual_autocorrelation(sample: pd.DataFrame, residuals: np.ndarray) -> float:
    """First-order autocorrelation of product-week residuals: evidence of persistent shocks."""
    weekly = (
        sample.assign(residual=residuals)
        .groupby(["product_id", "week_start"])["residual"]
        .sum()
        .reset_index()
    )
    lagged = weekly.groupby("product_id")["residual"].shift(1)
    return float(weekly["residual"].corr(lagged))


def _pool(estimates: pd.DataFrame) -> tuple[float, float, float]:
    """Precision-weighted mean, its variance and the between-product variance (Paule-Mandel)."""
    b, v = estimates["raw_elasticity"].to_numpy(), estimates["raw_std_error"].to_numpy() ** 2
    low, high = 0.0, 25.0

    def excess(tau2: float) -> float:
        w = 1 / (v + tau2)
        return float((w * (b - (w @ b) / w.sum()) ** 2).sum() - (len(b) - 1))

    if excess(0.0) <= 0:
        tau2 = 0.0
    else:
        for _ in range(60):
            mid = (low + high) / 2
            low, high = (mid, high) if excess(mid) > 0 else (low, mid)
        tau2 = (low + high) / 2
    tau2 = max(tau2, 0.05)  # never pretend products are identical
    w = 1 / (v + tau2)
    return float((w @ b) / w.sum()), float(1 / w.sum()), tau2


def _classify(row: pd.Series) -> tuple[str, str]:
    """Reliability label and which evidence the final estimate rests on."""
    if not row["identified"]:
        return "low", "category"
    if row["raw_elasticity"] >= 0 or row["weight_on_product"] < 0.15 or row["ci_high"] > -0.6:
        return "low", "blended"
    if row["std_error"] <= 0.40 and row["weight_on_product"] >= 0.45:
        return "high", "blended"
    return "medium", "blended"


def estimate_elasticities(
    panel: pd.DataFrame, with_specifications: bool = True
) -> ElasticityResults:
    """Estimate elasticities for every product in a prepared panel."""
    residuals, first_stage, f_statistic = fit_first_stage(panel)
    panel = _with_price_residual(panel, residuals)
    sample = panel[panel["usable"]].copy()
    category_ids = np.sort(sample["category_id"].unique())
    price_terms = [f"log_price_{c}" for c in category_ids]
    for c, term in zip(category_ids, price_terms, strict=True):
        sample[term] = sample["log_price"] * (sample["category_id"] == c)
    shared = [*CONTROLS, "price_residual"]
    sample, fit = _fit_poisson(sample, [*price_terms, *shared])
    table = fit.table().set_index("term")
    category_slope = dict(zip(category_ids, (fit[t] for t in price_terms), strict=True))

    # Everything except the price slope becomes a fixed offset. The product-region effect may
    # stay in it: the profiled intercepts re-estimate it.
    own_price = sample["log_price"].to_numpy() * sample["category_id"].map(category_slope)
    by_product = sample.groupby("product_id")
    category_of = by_product["category_id"].first()
    slopes = _product_slopes(
        sample, fit.linear_predictor - own_price, category_of.map(category_slope).to_numpy()
    ).set_index("product_id")
    slopes["category_id"] = category_of
    slopes["observations"] = by_product.size()
    slopes["price_variation"] = by_product["log_price"].std()
    slopes["identified"] = (by_product["week_start"].nunique() >= MIN_WEEKS) & (
        slopes["price_variation"] >= MIN_PRICE_VARIATION
    )
    slopes["cross_elasticity"] = max(fit["log_competitor"], 0.0)

    category_rows = []
    for category_id, term in zip(category_ids, price_terms, strict=True):
        members = slopes["category_id"] == category_id
        usable = slopes[members & slopes["identified"]]
        mean, mean_var, tau2 = _pool(usable if len(usable) >= 3 else slopes[slopes["identified"]])
        shared_var = fit.std_error(term) ** 2
        slopes.loc[members, ["pool_mean", "pool_var", "tau2", "shared_var"]] = [
            mean,
            mean_var,
            tau2,
            shared_var,
        ]
        category_rows.append(
            {
                "category_id": category_id,
                "elasticity": fit[term],
                "std_error": fit.std_error(term),
                "ci_low": table.loc[term, "ci_low"],
                "ci_high": table.loc[term, "ci_high"],
                "p_value": table.loc[term, "p_value"],
                "pooled_mean": mean,
                "between_product_sd": float(np.sqrt(tau2)),
                "products": int(members.sum()),
            }
        )

    products = _shrink(slopes.reset_index(), panel)
    specifications = compare_specifications(panel) if with_specifications else pd.DataFrame()
    logger.info(
        "elasticities estimated",
        extra={
            "products": len(products),
            "first_stage_f": round(f_statistic, 1),
            "reliability": products["reliability"].value_counts().to_dict(),
        },
    )
    return ElasticityResults(
        products=products,
        categories=pd.DataFrame(category_rows),
        controls=table.loc[shared].reset_index(),
        specifications=specifications,
        diagnostics={
            "first_stage_f": f_statistic,
            "cost_pass_through": first_stage["log_cost"] + first_stage["log_cost_lag"],
            "pearson_dispersion": fit.pearson_dispersion,
            "pseudo_r_squared": fit.r_squared,
            "observations": float(fit.n_obs),
            "zero_share": float((sample["units"] == 0).mean()),
            "residual_autocorrelation": _residual_autocorrelation(sample, fit.residuals),
        },
    )


def _shrink(estimates: pd.DataFrame, panel: pd.DataFrame) -> pd.DataFrame:
    """Combine each product's own slope with its category mean (empirical Bayes)."""
    v = estimates["raw_std_error"] ** 2
    weight = np.where(estimates["identified"], estimates["tau2"] / (estimates["tau2"] + v), 0.0)
    out = pd.DataFrame(
        {
            "product_id": estimates["product_id"],
            "category_id": estimates["category_id"],
            "raw_elasticity": estimates["raw_elasticity"],
            "raw_std_error": estimates["raw_std_error"],
            "category_elasticity": estimates["pool_mean"],
            "elasticity": weight * estimates["raw_elasticity"]
            + (1 - weight) * estimates["pool_mean"],
            "std_error": np.sqrt(
                (1 - weight) * estimates["tau2"]
                + (1 - weight) ** 2 * estimates["pool_var"]
                + estimates["shared_var"]
            ),
            "cross_elasticity": estimates["cross_elasticity"],
            "weight_on_product": weight,
            "price_variation": estimates["price_variation"],
            "observations": estimates["observations"],
            "identified": estimates["identified"],
        }
    )
    # Products with no usable history at all still need a (category-level) answer.
    category = panel.drop_duplicates("product_id").set_index("product_id")["category_id"]
    missing = category.index.difference(out["product_id"])
    if len(missing):
        pools = estimates.drop_duplicates("category_id").set_index("category_id")
        cat = category.loc[missing]
        filler = pd.DataFrame(
            {
                "product_id": missing,
                "category_id": cat.to_numpy(),
                "category_elasticity": pools.loc[cat, "pool_mean"].to_numpy(),
                "elasticity": pools.loc[cat, "pool_mean"].to_numpy(),
                "std_error": np.sqrt(
                    pools.loc[cat, ["tau2", "pool_var", "shared_var"]].sum(axis=1)
                ).to_numpy(),
                "cross_elasticity": pools.loc[cat, "cross_elasticity"].to_numpy(),
                "weight_on_product": 0.0,
                "price_variation": 0.0,
                "observations": 0,
                "identified": False,
            }
        )
        out = pd.concat([out, filler], ignore_index=True)
    out["ci_low"] = out["elasticity"] - _Z95 * out["std_error"]
    out["ci_high"] = out["elasticity"] + _Z95 * out["std_error"]
    labels = out.apply(_classify, axis=1, result_type="expand")
    out["reliability"], out["source"] = labels[0], labels[1]
    return out.drop(columns="identified").sort_values("product_id", ignore_index=True)
