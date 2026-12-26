"""The files a company can provide, their columns and what each one makes possible."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Kind(StrEnum):
    """How a column is read and checked."""

    TEXT = "text"
    DATE = "date"
    MONEY = "money"  # greater than zero
    AMOUNT = "amount"  # zero or more
    SHARE = "share"  # 0.15 or 15%
    COUNT = "count"  # whole number, zero or more
    QUANTITY = "quantity"  # whole number, one or more


@dataclass(frozen=True)
class Field:
    """One column. ``also`` lists other headings that mean the same."""

    name: str
    kind: Kind
    required: bool
    help: str
    example: str
    also: tuple[str, ...] = ()


@dataclass(frozen=True)
class FileSpec:
    """One file or worksheet."""

    name: str
    required: bool
    purpose: str
    key: tuple[str, ...]  # rows that repeat this key are duplicates
    fields: tuple[Field, ...]

    @property
    def required_fields(self) -> list[str]:
        return [f.name for f in self.fields if f.required]

    def field(self, name: str) -> Field:
        return next(f for f in self.fields if f.name == name)


_SKU = Field(
    "sku", Kind.TEXT, True, "Your product code", "BRK-1001",
    ("product", "item", "item number", "item no", "part number", "part no", "stock code",
     "stockcode", "product code", "product id", "article"),
)  # fmt: skip

FILES: tuple[FileSpec, ...] = (
    FileSpec(
        "sales", True, "Every order line. Two years is best, 26 weeks is the minimum.",
        ("order_id", "date", "sku", "customer", "unit_price", "quantity"),
        (
            Field("date", Kind.DATE, True, "Day of the sale", "2026-03-14",
                  ("order date", "invoice date", "invoicedate", "sale date", "transaction date")),
            _SKU,
            Field("quantity", Kind.QUANTITY, True, "Units sold", "2",
                  ("qty", "units", "units sold", "quantity sold")),
            Field("unit_price", Kind.MONEY, True, "Price per unit actually charged, before tax",
                  "48.60", ("price", "net price", "selling price", "sale price", "unit net price")),
            Field("list_price", Kind.MONEY, False, "Price per unit before any discount", "54.00",
                  ("list", "retail price", "catalog price", "msrp", "gross price")),
            Field("order_id", Kind.TEXT, False, "Order or invoice number", "SO-20418",
                  ("order", "invoice", "invoice number", "invoice no", "order number")),
            Field("customer", Kind.TEXT, False, "Customer code. A code is enough, no names needed",
                  "C-118", ("customer id", "account", "customer code", "client")),
            Field("segment", Kind.TEXT, False, "Customer group, for example Retail or Workshop",
                  "Workshop", ("customer segment", "customer type", "customer group", "channel")),
            Field("region", Kind.TEXT, False, "Sales region or branch", "Midwest",
                  ("branch", "territory", "location", "warehouse", "store")),
        ),
    ),
    FileSpec(
        "products", True, "One row per product.", ("sku",),
        (
            _SKU,
            Field("product_name", Kind.TEXT, True, "Description", "Ceramic Brake Pad Set, front",
                  ("name", "description", "product description", "item description", "title")),
            Field("category", Kind.TEXT, True, "Product group used for comparisons", "Brakes",
                  ("product group", "department", "family", "product category", "class")),
            Field("supplier", Kind.TEXT, False, "Main supplier", "Supplier A",
                  ("vendor", "manufacturer", "supplier name", "vendor name")),
            Field("lead_time_weeks", Kind.COUNT, False, "Weeks from order to delivery", "3",
                  ("lead time", "lead weeks", "leadtime")),
            Field("variable_cost", Kind.AMOUNT, False,
                  "Freight, picking and packing per unit, on top of the purchase cost", "2.10",
                  ("freight", "shipping cost", "handling cost", "fulfillment cost")),
            Field("price_floor", Kind.MONEY, False,
                  "Lowest allowed list price, for example a minimum advertised price", "49.99",
                  ("map", "map price", "minimum advertised price", "minimum price")),
        ),
    ),
    FileSpec(
        "costs", False, "Purchase cost of each product and the day each cost took effect.",
        ("sku", "effective_date"),
        (
            _SKU,
            Field("effective_date", Kind.DATE, True, "First day of this cost", "2026-02-01",
                  ("date", "start date", "valid from", "from date", "cost date")),
            Field("unit_cost", Kind.MONEY, True, "Landed cost per unit", "31.40",
                  ("cost", "purchase price", "landed cost", "supplier cost", "cogs")),
        ),
    ),
    FileSpec(
        "prices", False, "List price of each product and the day each price took effect.",
        ("sku", "effective_date"),
        (
            _SKU,
            Field("effective_date", Kind.DATE, True, "First day of this price", "2026-02-15",
                  ("date", "start date", "valid from", "from date", "price date")),
            Field("list_price", Kind.MONEY, True, "Price per unit before any discount", "54.00",
                  ("price", "list", "retail price", "new price")),
            Field("promotion", Kind.SHARE, False, "Temporary discount for all customers", "15%",
                  ("promo", "promo discount", "discount", "promotion discount")),
        ),
    ),
    FileSpec(
        "inventory", False, "Stock counts. Weekly counts are best.", ("sku", "date", "region"),
        (
            _SKU,
            Field("date", Kind.DATE, True, "Day of the count", "2026-03-16",
                  ("snapshot date", "count date", "stock date", "week")),
            Field("on_hand", Kind.COUNT, True, "Units available to sell", "24",
                  ("stock", "stock on hand", "qty on hand", "quantity on hand", "available")),
            Field("on_order", Kind.COUNT, False, "Units ordered but not received", "40",
                  ("open orders", "qty on order", "incoming")),
            Field("region", Kind.TEXT, False, "Same region names as in sales", "Midwest",
                  ("branch", "location", "warehouse", "store")),
        ),
    ),
    FileSpec(
        "competitor_prices", False, "Prices of the same product at other sellers.",
        ("competitor", "sku", "date"),
        (
            Field("competitor", Kind.TEXT, True, "Seller", "Seller B",
                  ("competitor name", "seller", "retailer", "source")),
            _SKU,
            Field("date", Kind.DATE, True, "Day the price was seen", "2026-03-16",
                  ("observed date", "price date", "scrape date", "seen on")),
            Field("price", Kind.MONEY, True, "Price per unit", "52.95",
                  ("competitor price", "their price", "observed price")),
        ),
    ),
    FileSpec(
        "returns", False, "Goods customers sent back.", ("order_id", "date", "sku", "quantity"),
        (
            Field("date", Kind.DATE, True, "Day of the return", "2026-03-20",
                  ("return date", "credit date")),
            _SKU,
            Field("quantity", Kind.QUANTITY, True, "Units returned, as a positive number", "1",
                  ("qty", "units", "units returned")),
            Field("order_id", Kind.TEXT, False, "Original order number", "SO-20418",
                  ("order", "invoice", "credit note")),
        ),
    ),
)  # fmt: skip
SPEC = {spec.name: spec for spec in FILES}


def plain(heading: object) -> str:
    """Heading without case, punctuation or extra spaces, for comparisons."""
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(heading))  # InvoiceDate -> Invoice Date
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def suggest_mapping(spec: FileSpec, headings: list[str]) -> dict[str, str]:
    """Match a file's own headings to our fields: {field: heading}. Exact names win."""
    available = {plain(h): h for h in reversed(headings)}
    mapping: dict[str, str] = {}
    for names in (lambda f: (f.name,), lambda f: f.also):
        for field in spec.fields:
            if field.name in mapping:
                continue
            for name in names(field):
                heading = available.get(plain(name))
                if heading is not None and heading not in mapping.values():
                    mapping[field.name] = heading
                    break
    return mapping
