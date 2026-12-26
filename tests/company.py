"""Files of an invented company, with the headings and formats a real export might have."""

from __future__ import annotations

import numpy as np
import pandas as pd

TODAY = pd.Timestamp("2026-06-15")
WEEKS = 80


def company_files(seed: int = 3, products: int = 24) -> dict[str, pd.DataFrame]:
    """Sales, products, costs, stock counts, competitor prices and returns as text tables."""
    rng = np.random.default_rng(seed)
    monday = TODAY - pd.Timedelta(weeks=WEEKS)
    weeks = pd.date_range(monday, periods=WEEKS, freq="7D")
    codes = [f"{i:05d}" for i in range(1, products + 1)]  # leading zeros must survive
    cost0 = rng.uniform(5, 60, products)
    steps = rng.normal(0, 0.05, (products, WEEKS)) * (rng.random((products, WEEKS)) < 0.12)
    cost = np.round(cost0[:, None] * np.exp(np.cumsum(steps, axis=1)), 2)
    price = np.round(cost / rng.uniform(0.55, 0.68, products)[:, None], 2)
    demand = 25 * (price / price[:, :1]) ** -2.2
    sales = []
    for p, code in enumerate(codes):
        for t, week in enumerate(weeks):
            for branch, share in (("North", 0.6), ("South", 0.4)):
                units = rng.poisson(demand[p, t] * share)
                if units:
                    day = week + pd.Timedelta(days=int(rng.integers(0, 5)))
                    sales.append((day, code, units, price[p, t], branch))
    lines = pd.DataFrame(sales, columns=["day", "code", "units", "price", "branch"])
    changed = np.diff(cost, axis=1, prepend=0) != 0
    p, t = np.nonzero(changed)
    counts = [(c, w, b) for c in codes for w in weeks for b in ("North", "South")]
    return {
        "sales": pd.DataFrame(
            {
                "Invoice Date": lines["day"].dt.strftime("%d/%m/%Y"),
                "Invoice No": [f"A{i}" for i in range(len(lines))],
                "Item": lines["code"],
                "Qty": lines["units"].astype(str),
                "Net Price": lines["price"].map("${:,.2f}".format),
                "Customer ID": [f"C{i % 40}" for i in range(len(lines))],
                "Branch": lines["branch"],
            }
        ),
        "products": pd.DataFrame(
            {
                "Item": codes,
                "Description": [f"Part {c}" for c in codes],
                "Product Group": ["Brakes" if i % 2 else "Filters" for i in range(products)],
                "Vendor": [f"Supplier {i % 6}" for i in range(products)],
                "Lead time": "2",
                "Freight": "1.10",
            }
        ),
        "costs": pd.DataFrame(
            {
                "Item": [codes[i] for i in p],
                "Valid from": [weeks[i].strftime("%Y-%m-%d") for i in t],
                "Landed cost": [f"{c:.2f}" for c in cost[p, t]],
            }
        ),
        "inventory": pd.DataFrame(counts, columns=["Item", "Count date", "Branch"]).assign(
            **{"Count date": lambda d: d["Count date"].dt.strftime("%Y-%m-%d"), "Stock": "120"}
        ),
        "returns": pd.DataFrame(
            {"Item": codes[:6], "Return date": weeks[-20].strftime("%Y-%m-%d"), "Units": "3"}
        ),
    }


def raw(files: dict[str, pd.DataFrame] | None = None) -> dict[str, pd.DataFrame]:
    """Tables as the readers return them, with spreadsheet row numbers."""
    from pricepilot.onboarding.readers import read_uploads

    files = files or company_files()
    return read_uploads(
        [(f"{name}.csv", frame.to_csv(index=False).encode()) for name, frame in files.items()]
    )
