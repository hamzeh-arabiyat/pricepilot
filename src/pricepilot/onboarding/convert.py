"""Convert checked files into the source tables of the database, one row per product and week."""

from __future__ import annotations

import pandas as pd

from pricepilot.onboarding.checks import CheckedData

UNSPECIFIED = "Unspecified"
DEFAULT_LEAD_WEEKS = 2


def _week(dates: pd.Series) -> pd.Series:
    return dates - pd.to_timedelta(dates.dt.day_of_week, unit="D")


def _ids(names: pd.Series, known: dict[str, int] | None = None) -> dict[str, int]:
    """Number names from 1. Names seen in an earlier import keep their number."""
    ids = dict(known or {})
    following = max(ids.values(), default=0) + 1
    for name in sorted(set(names) - set(ids)):
        ids[name] = following
        following += 1
    return ids


def to_source_tables(
    data: CheckedData, known: dict[str, dict[str, int]] | None = None
) -> tuple[dict[str, pd.DataFrame], list[str]]:
    """Build every source table. Returns the tables and notes on what had to be assumed.

    ``known`` holds the numbers already given to products, categories, suppliers and regions, so
    that forecasts and decisions made before this import still point to the right ones.
    Products without a cost cannot be priced and are left out; the notes say how many.
    """
    notes: list[str] = []
    files = data.tables
    costed = set(files["costs"]["sku"]) if "costs" in files else set()
    sold = set(files["sales"]["sku"])
    catalogue = files["products"][files["products"]["sku"].isin(costed & sold)].copy()
    skipped = len(sold - costed)
    if skipped:
        notes.append(f"{skipped} products have sales but no cost. They are left out.")
    if catalogue.empty:
        raise ValueError("No product has both sales and a cost, so nothing can be priced.")

    def text(frame: pd.DataFrame, column: str) -> pd.Series:
        if column not in frame:
            return pd.Series(UNSPECIFIED, index=frame.index)
        return frame[column].fillna(UNSPECIFIED)

    sales = files["sales"][files["sales"]["sku"].isin(catalogue["sku"])].copy()
    sales["week_start"], sales["region"] = _week(sales["date"]), text(sales, "region")
    # The last week counts only if it is complete; a half week would look like falling demand.
    last_day, last_week = sales["date"].max(), sales["week_start"].max()
    if last_day < last_week + pd.Timedelta(days=4) and sales["week_start"].nunique() > 1:
        sales = sales[sales["week_start"] < last_week]
        notes.append(f"The unfinished week of {last_week:%d %B %Y} is left out.")
    catalogue = catalogue[catalogue["sku"].isin(sales["sku"])]
    weeks = pd.date_range(sales["week_start"].min(), sales["week_start"].max(), freq="7D")

    known = known or {}
    product_ids = _ids(catalogue["sku"], known.get("products"))
    category_ids = _ids(catalogue["category"], known.get("categories"))
    supplier_ids = _ids(text(catalogue, "supplier"), known.get("suppliers"))
    region_ids = _ids(sales["region"], known.get("regions"))
    first_sale = sales.groupby("sku")["week_start"].min()

    prices, assumed = _weekly_prices(files, sales, catalogue["sku"], weeks, first_sale)
    notes += assumed
    prices["product_id"] = prices["sku"].map(product_ids)

    lead = catalogue.get("lead_time_weeks", None)
    supplier = text(catalogue, "supplier")
    weeks_by_supplier = (
        lead.groupby(supplier).median() if lead is not None else pd.Series(dtype=float)
    )
    if lead is None or weeks_by_supplier.isna().any():
        notes.append(f"Unknown lead times are set to {DEFAULT_LEAD_WEEKS} weeks.")
    freight = catalogue.get("variable_cost", None)
    if freight is None or freight.isna().any():
        notes.append(
            "Unknown freight and handling costs count as zero, so contribution is too high."
        )

    customers, transactions, items = _orders(sales, product_ids, region_ids, prices)
    tables = {
        "categories": pd.DataFrame(
            {
                "category_id": list(category_ids.values()),
                "category_code": [f"C{i:02d}" for i in category_ids.values()],
                "category_name": list(category_ids),
            }
        ),
        "regions": pd.DataFrame(
            {"region_id": list(region_ids.values()), "region_name": list(region_ids)}
        ),
        "suppliers": pd.DataFrame(
            {
                "supplier_id": list(supplier_ids.values()),
                "supplier_name": list(supplier_ids),
                "country": "--",
                "lead_time_weeks": [
                    max(1, round(weeks_by_supplier.get(s, DEFAULT_LEAD_WEEKS) or 1))
                    if pd.notna(weeks_by_supplier.get(s, DEFAULT_LEAD_WEEKS))
                    else DEFAULT_LEAD_WEEKS
                    for s in supplier_ids
                ],
            }
        ),
        "products": pd.DataFrame(
            {
                "product_id": catalogue["sku"].map(product_ids),
                "sku": catalogue["sku"],
                "product_name": catalogue["product_name"].str.slice(0, 120),
                "category_id": catalogue["category"].map(category_ids),
                "supplier_id": supplier.map(supplier_ids),
                "brand_tier": UNSPECIFIED,
                "variable_cost": 0.0 if freight is None else freight.fillna(0.0),
                "launch_date": catalogue["sku"].map(first_sale).dt.date,
                "price_floor": catalogue.get("price_floor", None),
            }
        ),
        "customers": customers,
        "product_prices": prices.drop(columns="sku").assign(
            week_start=prices["week_start"].dt.date
        ),
        "transactions": transactions,
        "transaction_items": items,
    }
    current_regions = {name: region_ids[name] for name in sorted(sales["region"].unique())}
    tables |= _optional_tables(files, product_ids, current_regions, weeks)
    for name in ("inventory", "competitor_prices", "returns"):
        if name not in files:
            notes.append(f"No {name.replace('_', ' ')} file was provided.")
    return tables, notes


def _step(
    frame: pd.DataFrame, value: str, skus: pd.Series, weeks: pd.DatetimeIndex
) -> pd.DataFrame:
    """Value in force in each week (columns) for each product (rows)."""
    effective = frame.assign(week=_week(frame["effective_date"])).sort_values("effective_date")
    wide = effective.groupby(["sku", "week"])[value].last().unstack().reindex(skus)
    return wide.reindex(columns=weeks.union(wide.columns)).ffill(axis=1)[weeks]


def _weekly_prices(
    files: dict[str, pd.DataFrame],
    sales: pd.DataFrame,
    skus: pd.Series,
    weeks: pd.DatetimeIndex,
    first_sale: pd.Series,
) -> tuple[pd.DataFrame, list[str]]:
    """List price, promotion and cost for each product and week since its first sale."""
    notes = []
    cost = _step(files["costs"], "unit_cost", skus, weeks)
    unknown = cost.isna().any(axis=1)
    if unknown.any():
        notes.append(
            f"{int(unknown.sum())} products have weeks before their first known cost. "
            "Those weeks use the first known cost."
        )
    cost = cost.bfill(axis=1).fillna(  # costs that start after the last week of sales
        {w: files["costs"].groupby("sku")["unit_cost"].first() for w in weeks}
    )
    promotion = pd.DataFrame(0.0, index=skus, columns=weeks)
    if "prices" in files:
        listed = _step(files["prices"], "list_price", skus, weeks)
        if "promotion" in files["prices"]:
            filled = files["prices"].fillna({"promotion": 0.0})
            promotion = _step(filled, "promotion", skus, weeks).fillna(0.0)
    else:
        listed = pd.DataFrame(index=skus, columns=weeks, dtype=float)
    column = "list_price" if "list_price" in sales else "unit_price"
    seen = sales.groupby(["sku", "week_start"])[column]
    # Without list prices, the upper end of what customers paid is the closest observable.
    paid = seen.median() if column == "list_price" else seen.quantile(0.9)
    paid = paid.unstack().reindex(index=skus, columns=weeks).ffill(axis=1).bfill(axis=1)
    inferred = listed.isna().any(axis=1)
    if inferred.any():
        source = "order lines" if column == "list_price" else "the highest usual price paid"
        notes.append(f"List prices of {int(inferred.sum())} products are taken from {source}.")
    listed = listed.fillna(paid)
    long = pd.DataFrame(
        {
            "list_price": listed.stack(),
            "promo_discount_pct": promotion.stack(),
            "unit_cost": cost.stack(),
        }
    ).rename_axis(["sku", "week_start"]).reset_index()  # fmt: skip
    long[["list_price", "unit_cost"]] = long[["list_price", "unit_cost"]].round(2).clip(lower=0.01)
    return long[long["week_start"] >= long["sku"].map(first_sale)], notes


def _orders(
    sales: pd.DataFrame,
    product_ids: dict[str, int],
    region_ids: dict[str, int],
    prices: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Customers, orders and order lines. Repeated lines of a product in one order are added up."""
    sales = sales.reset_index(drop=True)
    for column in ("customer", "segment", "order_id"):
        if column not in sales:
            sales[column] = None
    sales["customer"] = sales["customer"].fillna("Not recorded")
    sales["segment"] = sales["segment"].fillna(UNSPECIFIED)
    who = ["customer", "segment", "region"]  # one customer may buy in several branches
    customer = sales.groupby(who, sort=True).ngroup() + 1
    order = sales["order_id"].fillna("line " + sales.index.astype(str).to_series(index=sales.index))
    sales = sales.assign(
        customer_id=customer,
        transaction_id=pd.factorize(
            order + "|" + customer.astype(str) + "|" + sales["date"].astype(str)
        )[0] + 1,
        product_id=sales["sku"].map(product_ids),
        value=sales["quantity"] * sales["unit_price"],
    )  # fmt: skip
    customers = sales.drop_duplicates("customer_id")
    customers = pd.DataFrame(
        {
            "customer_id": customers["customer_id"],
            "customer_name": customers["customer"].str.slice(0, 80),
            "segment": customers["segment"].str.slice(0, 40),
            "region_id": customers["region"].map(region_ids),
            "state": "--",
            "discount_tier": UNSPECIFIED,
            "signup_date": sales["date"].min().date(),
        }
    )
    head = sales.drop_duplicates("transaction_id")
    transactions = pd.DataFrame(
        {
            "transaction_id": head["transaction_id"],
            "customer_id": head["customer_id"],
            "transaction_date": head["date"].dt.date,
        }
    )
    lines = (
        sales.groupby(["transaction_id", "product_id", "week_start"])[["quantity", "value"]]
        .sum()
        .reset_index()
        .merge(prices.drop(columns="sku"), on=["product_id", "week_start"])
    )
    lines["unit_price"] = (lines["value"] / lines["quantity"]).round(2).clip(lower=0.01)
    lines["list_price"] = lines[["list_price", "unit_price"]].max(axis=1)
    offered = lines["list_price"] * (1 - lines["promo_discount_pct"])
    lines["customer_discount_pct"] = (1 - lines["unit_price"] / offered).clip(0, 0.99).round(4)
    lines["quantity"] = lines["quantity"].astype(int)
    lines["line_id"] = range(1, len(lines) + 1)
    columns = [
        "line_id", "transaction_id", "product_id", "quantity", "list_price",
        "promo_discount_pct", "customer_discount_pct", "unit_price", "unit_cost",
    ]  # fmt: skip
    return customers, transactions, lines[columns]


def _optional_tables(
    files: dict[str, pd.DataFrame],
    product_ids: dict[str, int],
    region_ids: dict[str, int],
    weeks: pd.DatetimeIndex,
) -> dict[str, pd.DataFrame]:
    """Competitor prices, stock counts and returns, when provided."""
    tables: dict[str, pd.DataFrame] = {}

    def usable(name: str, column: str = "date") -> pd.DataFrame:
        frame = files[name][files[name]["sku"].isin(product_ids)].copy()
        frame["product_id"] = frame["sku"].map(product_ids)
        frame["week_start"] = _week(frame[column])
        return frame[frame["week_start"].isin(weeks)]

    if "competitor_prices" in files:
        quotes = usable("competitor_prices")
        ids = _ids(quotes["competitor"])
        tables["competitors"] = pd.DataFrame(
            {
                "competitor_id": list(ids.values()),
                "competitor_name": [n[:60] for n in ids],
                "competitor_type": UNSPECIFIED,
            }
        )
        latest = quotes.sort_values("date").drop_duplicates(
            ["competitor", "product_id", "week_start"], keep="last"
        )
        tables["competitor_prices"] = pd.DataFrame(
            {
                "competitor_id": latest["competitor"].map(ids),
                "product_id": latest["product_id"],
                "observed_date": latest["week_start"].dt.date,
                "price": latest["price"].round(2),
            }
        )
    if "inventory" in files:
        counts = usable("inventory")
        if "region" not in counts or len(region_ids) == 1:
            counts["region"] = next(iter(region_ids))
        counts = counts[counts["region"].isin(region_ids)]
        if "on_order" not in counts:
            counts["on_order"] = 0
        opening = counts.sort_values("date").drop_duplicates(
            ["product_id", "region", "week_start"], keep="last"
        )
        tables["inventory_snapshots"] = pd.DataFrame(
            {
                "product_id": opening["product_id"],
                "region_id": opening["region"].map(region_ids),
                "week_start": opening["week_start"].dt.date,
                "on_hand_start": opening["on_hand"].astype(int),
                "units_received": 0,
                "on_hand_end": opening["on_hand"].astype(int),
                "on_order": opening["on_order"].fillna(0).astype(int),
            }
        )
    if "returns" in files:
        back = usable("returns")
        tables["returns"] = (
            back.groupby(["product_id", "week_start"])["quantity"].sum().astype(int).reset_index()
        )
        tables["returns"]["week_start"] = tables["returns"]["week_start"].dt.date
    return tables
