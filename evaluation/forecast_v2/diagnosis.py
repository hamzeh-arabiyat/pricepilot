"""Where does the forecast error come from? Run before any new model was chosen."""

from __future__ import annotations

import numpy as np
import pandas as pd

from evaluation.forecast_v2.uci import HORIZON, WEEK, Sales


def _bands(values: pd.Series, count: int = 4) -> pd.Series:
    """Equal-sized groups, low to high, labelled with their range."""
    ranked = pd.qcut(values.rank(method="first"), count, labels=False)
    low, high = values.groupby(ranked).min(), values.groupby(ranked).max()
    label = {b: f"{b + 1}: {low[b]:.3g} to {high[b]:.3g}" for b in low.index}
    return ranked.map(label).fillna("unknown")


DIMENSIONS = {
    "sales volume (units a week)": "mean_13",
    "demand interval (weeks)": "interval",
    "volatility (CV of weekly sales)": "cv",
    "product age (weeks)": "age",
    "customer concentration (HHI)": "customer_hhi",
    "average order size": "order_mean",
    "share of units in bulk orders": "bulk_share",
    "UK share of units": "uk_share",
    "seasonal lift last year": "last_year_lift",
    "price volatility": "price_std",
    "days since last sale": "days_since_sale",
}


def attribution(rows: pd.DataFrame, forecast: str, actual: str = "y") -> pd.DataFrame:
    """Error, bias and share of the total absolute error by dimension and band."""
    rows = rows.assign(cv=rows["std_26"] / rows["mean_26"].where(rows["mean_26"] > 0))
    rows["error"] = rows[forecast] - rows[actual]
    total, units = rows["error"].abs().sum(), rows[actual].sum()
    cuts = {name: _bands(rows[column]) for name, column in DIMENSIONS.items()}
    cuts["category"] = rows["group"]
    cuts["period"] = rows["origin"].dt.strftime("%d %b %Y")
    out = []
    for name, cut in cuts.items():
        for band, part in rows.groupby(cut):
            out.append(
                {"dimension": name, "band": band, "forecasts": len(part),
                 "share_of_units": part[actual].sum() / units,
                 "share_of_error": part["error"].abs().sum() / total,
                 "wape": part["error"].abs().sum() / max(part[actual].sum(), 1),
                 "bias": part["error"].sum() / max(part[actual].sum(), 1)}
            )  # fmt: skip
    return pd.DataFrame(out)


def concentration(rows: pd.DataFrame, forecast: str, actual: str = "y") -> pd.DataFrame:
    """How many products make up half, 80% and 90% of the error, and of the units."""
    error = (rows[forecast] - rows[actual]).abs().groupby(rows["sku"]).sum().sort_values()[::-1]
    units = rows.groupby("sku")[actual].sum()
    out = []
    for share in (0.5, 0.8, 0.9):
        count = int((error.cumsum() < share * error.sum()).sum()) + 1
        top = error.index[:count]
        out.append(
            {"share_of_error": share, "products": count, "share_of_products": count / len(error),
             "share_of_units": units[top].sum() / units.sum()}
        )  # fmt: skip
    return pd.DataFrame(out)


def order_luck(
    sales: Sales, origins: list[pd.Timestamp], draws: int = 200, seed: int = 0
) -> pd.DataFrame:
    """Error left if the true demand rate of every product were known.

    Customers arrive by chance. Each customer who bought in a period is redrawn a Poisson(1)
    number of times with all their units of that product, so the expected total equals what was
    really sold. The spread of the redrawn totals is luck that no forecast can remove. It is an
    estimate: it takes the realised sales as the true rate and ignores products that sold nothing.
    """
    rng = np.random.default_rng(seed)
    out = []
    for origin in origins:
        lines = sales.lines[sales.lines["cancelled_at"].isna()]
        lines = lines[lines["week"].between(origin, origin + (HORIZON - 1) * WEEK)]
        lines = lines[lines["StockCode"].isin(sales.eligible(origin))]
        buyer = lines["customer"].astype(str).where(lines["customer"].notna(), lines["Invoice"])
        size = lines.groupby(["StockCode", buyer])["Quantity"].sum()
        code = pd.factorize(size.index.get_level_values(0))[0]
        actual = np.bincount(code, size)
        drawn = np.array(
            [np.bincount(code, size * rng.poisson(1.0, len(size))) for _ in range(draws)]
        )
        for name, centre in (("mean", actual), ("median", np.median(drawn, axis=0))):
            error = np.abs(drawn - centre).mean(axis=0).sum()
            out.append({"origin": origin, "forecast": name, "wape": error / actual.sum()})
    return pd.DataFrame(out)


def bulk_effect(sales: Sales, rows: pd.DataFrame, forecast: str) -> pd.DataFrame:
    """Error by the largest single customer's share of what was sold in the period."""
    parts = []
    for origin, part in rows.groupby("origin"):
        lines = sales.lines[sales.lines["cancelled_at"].isna()]
        lines = lines[lines["week"].between(origin, origin + (HORIZON - 1) * WEEK)]
        buyer = lines["customer"].astype(str).where(lines["customer"].notna(), lines["Invoice"])
        largest = lines.groupby(["StockCode", buyer])["Quantity"].sum().groupby(level=0).max()
        parts.append(part.assign(largest=part["sku"].map(largest).fillna(0)))
    rows = pd.concat(parts)
    error = rows[forecast] - rows["y"]
    share = rows["largest"] / rows["y"].where(rows["y"] > 0)
    cut = pd.cut(share, [0, 0.25, 0.5, 0.75, 1], labels=["<25%", "25-50%", "50-75%", ">75%"])
    cut = cut.astype(object).where(rows["y"] > 0, "nothing sold")
    # What the error would be if the largest customer's units were known and simply added.
    return (
        pd.DataFrame({"cut": cut, "error": error.abs(), "under": error.clip(upper=0).abs(),
                      "units": rows["y"], "forecasts": 1})
        .groupby("cut").sum()
        .assign(share_of_error=lambda d: d["error"] / d["error"].sum(),
                share_of_units=lambda d: d["units"] / d["units"].sum(),
                wape=lambda d: d["error"] / d["units"].where(d["units"] > 0))
        .drop(columns=["error", "units"]).reset_index(names="largest_customer_share")
    )  # fmt: skip
