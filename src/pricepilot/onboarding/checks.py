"""Turn raw text into checked tables. Every rejected or changed value is reported with its row.

Nothing is repaired silently. A problem that could change the meaning of a whole column, such as
an ambiguous date order or two currencies, stops the import until the user decides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pricepilot.onboarding.schema import SPEC, Kind, suggest_mapping

EARLIEST = pd.Timestamp("2000-01-01")
UNIT_ERROR_RATIO = 10.0  # price this far from the product's usual price: probably a box, not a unit
UNUSUAL_RATIO = 3.0
_CURRENCIES = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "C$": "CAD"}
ISSUE_COLUMNS = ["file", "row", "column", "rule", "value", "effect", "message"]


@dataclass
class Options:
    """Choices only the user can make."""

    mapping: dict[str, dict[str, str]] = field(default_factory=dict)  # {file: {field: heading}}
    day_first: bool | None = None  # how to read 03/04/2026


@dataclass
class CheckedData:
    """Accepted rows per file, the mapping used and everything the user should know."""

    tables: dict[str, pd.DataFrame]
    mapping: dict[str, dict[str, str]]
    issues: pd.DataFrame
    rows_read: dict[str, int]
    currency: str | None

    @property
    def blockers(self) -> pd.DataFrame:
        """Problems that must be solved before the data can be imported."""
        return self.issues[self.issues["effect"] == "stops import"]

    @property
    def rejected(self) -> int:
        rows = self.issues[self.issues["effect"] == "row rejected"]
        return len(rows.drop_duplicates(["file", "row"]))


class _Report:
    def __init__(self) -> None:
        self.frames: list[pd.DataFrame] = []

    def add(
        self, file: str, column: str, rule: str, values: pd.Series, effect: str, message: str
    ) -> None:
        if len(values):
            self.frames.append(
                pd.DataFrame(
                    {
                        "file": file,
                        "row": values.index,
                        "column": column,
                        "rule": rule,
                        "value": values.astype(str).str.slice(0, 80).to_numpy(),
                        "effect": effect,
                        "message": message,
                    }
                )
            )

    def block(self, file: str, column: str, rule: str, value: str, message: str) -> None:
        self.add(file, column, rule, pd.Series([value], index=[0]), "stops import", message)

    def table(self) -> pd.DataFrame:
        if not self.frames:
            return pd.DataFrame(columns=ISSUE_COLUMNS)
        return pd.concat(self.frames, ignore_index=True)[ISSUE_COLUMNS]


def check(
    raw: dict[str, pd.DataFrame], options: Options | None = None, today: pd.Timestamp | None = None
) -> CheckedData:
    """Map headings, read every value, and apply all rules within and across files."""
    options, report = options or Options(), _Report()
    today = (today or pd.Timestamp.now()).normalize()
    currencies: dict[str, str] = {}
    tables, mappings = {}, {}
    for name, spec in SPEC.items():
        if name not in raw:
            if spec.required:
                report.block(name, "", "missing_file", "", f"Provide {name}: {spec.purpose}")
            continue
        frame, chosen = raw[name], options.mapping.get(name, {})
        mapping = suggest_mapping(spec, list(frame.columns)) | chosen
        mapping = {f: h for f, h in mapping.items() if h}
        for unknown in {h for h in mapping.values() if h not in frame.columns}:
            report.block(name, "", "unknown_heading", unknown, f"No column is called '{unknown}'.")
            mapping = {f: h for f, h in mapping.items() if h != unknown}
        mappings[name] = mapping
        missing = [f for f in spec.required_fields if f not in mapping]
        for column in missing:
            report.block(
                name,
                column,
                "missing_column",
                "",
                f"Which column holds '{column}' ({spec.field(column).help.lower()})? "
                f"Found: {', '.join(frame.columns)}.",
            )
        if not missing:
            tables[name] = _read_table(name, frame, mapping, options, today, currencies, report)
    if len(set(currencies.values())) > 1:
        found = ", ".join(f"{c} in {f}" for f, c in currencies.items())
        report.block(
            "all files", "", "mixed_currency", found, "Convert everything to one currency."
        )
    if not report.frames or not (report.table()["effect"] == "stops import").any():
        tables = _across_files(tables, report)
    return CheckedData(
        tables=tables,
        mapping=mappings,
        issues=report.table(),
        rows_read={name: len(frame) for name, frame in raw.items()},
        currency=next(iter(currencies.values()), None),
    )


def _read_table(
    name: str,
    raw: pd.DataFrame,
    mapping: dict[str, str],
    options: Options,
    today: pd.Timestamp,
    currencies: dict[str, str],
    report: _Report,
) -> pd.DataFrame:
    spec = SPEC[name]
    out, bad = pd.DataFrame(index=raw.index), pd.Series(False, index=raw.index)
    for column in spec.fields:
        if column.name not in mapping:
            continue
        text = raw[mapping[column.name]]
        if column.kind is Kind.TEXT:
            values = text.str.replace(r"\s+", " ", regex=True).where(text != "")
            readable = pd.Series(True, index=text.index)
        elif column.kind is Kind.DATE:
            values, readable = _dates(name, column.name, text, options.day_first, report)
        else:
            values, readable = _numbers(name, column.name, text, currencies, report)
            if column.kind is Kind.SHARE:
                percent = text.str.contains("%", regex=False) | (values > 1)
                values = values.where(~percent, values / 100)
        empty = text == ""
        if column.required:
            report.add(
                name,
                column.name,
                "missing_value",
                text[empty],
                "row rejected",
                f"'{column.name}' is empty.",
            )
            bad |= empty
        unreadable = ~empty & ~readable
        report.add(
            name,
            column.name,
            "unreadable",
            text[unreadable],
            "row rejected",
            f"Cannot be read as a {'date' if column.kind is Kind.DATE else 'number'}.",
        )
        bad |= unreadable
        wrong, message = _out_of_range(column.kind, values, today)
        wrong &= readable & ~empty
        report.add(name, column.name, "not_allowed", text[wrong], "row rejected", message)
        bad |= wrong
        out[column.name] = values
    out = out[~bad]

    everything = [c for c in out.columns if c in spec.key or name != "sales"]
    exact = out.duplicated(everything) & out.duplicated()
    # Two identical order lines without an order number may be two real sales.
    if name != "sales" or "order_id" in out:
        report.add(
            name,
            "",
            "duplicate",
            out.loc[exact, "sku"],
            "row rejected",
            "The same row appears more than once. One copy is kept.",
        )
        out = out[~exact]
    if name not in ("sales", "returns"):
        keys = [c for c in spec.key if c in out]
        conflict = out.duplicated(keys, keep="last")
        report.add(
            name,
            "",
            "conflict",
            out.loc[conflict, "sku"],
            "row rejected",
            f"Another row has the same {' and '.join(keys)}. The last one is kept.",
        )
        out = out[~conflict]
    return out


def _out_of_range(kind: Kind, values: pd.Series, today: pd.Timestamp) -> tuple[pd.Series, str]:
    if kind is Kind.DATE:
        return (values > today) | (values < EARLIEST), f"Outside {EARLIEST.year} to today."
    if kind is Kind.MONEY:
        return values <= 0, "Must be more than zero."
    if kind is Kind.AMOUNT:
        return values < 0, "Must not be negative."
    if kind is Kind.SHARE:
        return (values < 0) | (values >= 0.95), "Must be between 0% and 95%."
    if kind is Kind.COUNT:
        return (values < 0) | (values % 1 != 0), "Must be a whole number, zero or more."
    if kind is Kind.QUANTITY:
        message = "Must be a whole number above zero. Put goods sent back into the returns file."
        return (values <= 0) | (values % 1 != 0), message
    return pd.Series(False, index=values.index), ""


def _dates(
    file: str, column: str, text: pd.Series, day_first: bool | None, report: _Report
) -> tuple[pd.Series, pd.Series]:
    """Read ISO dates directly. For 03/04/2026 the column must prove which part is the day."""
    values = pd.Series(pd.NaT, index=text.index, dtype="datetime64[ns]")
    iso = text.str.match(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}([T ].*)?$")
    head = text[iso].str.extract(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
    values[iso] = pd.to_datetime(head[0] + "-" + head[1] + "-" + head[2], errors="coerce")
    parts = text[~iso].str.extract(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?:[T ].*)?$")
    parts = parts.dropna().astype(int)
    if len(parts):
        first, second = (parts[0] > 12).any(), (parts[1] > 12).any()
        if first and second:
            example = text[parts.index[parts[0] > 12][0]], text[parts.index[parts[1] > 12][0]]
            report.block(
                file,
                column,
                "mixed_date_order",
                " and ".join(example),
                "Some dates start with the day, others with the month. Use 2026-03-14.",
            )
        elif not first and not second and day_first is None:
            report.block(
                file,
                column,
                "ambiguous_date",
                text[parts.index[0]],
                "This can be read two ways. Choose day first or month first.",
            )
        day, month = (0, 1) if first or (day_first and not second) else (1, 0)
        year = parts[2].where(parts[2] > 99, 2000 + parts[2])
        values[parts.index] = pd.to_datetime(
            {"year": year, "month": parts[month], "day": parts[day]}, errors="coerce"
        )
    other = values.isna() & (text != "") & ~iso & ~text.index.isin(parts.index)
    if other.any():  # written dates such as 14 Mar 2026
        written = text[other].where(text[other].str.contains(r"[A-Za-z]{3}", regex=True))
        values[other] = pd.to_datetime(written, errors="coerce", format="mixed")
    return values, values.notna()


def _numbers(
    file: str, column: str, text: pd.Series, currencies: dict[str, str], report: _Report
) -> tuple[pd.Series, pd.Series]:
    """Read numbers with currency signs and either decimal style, but not a mix of styles."""
    symbols = text.str.extract(r"^\s*([A-Z]{0,2}[$€£¥])|([$€£¥])\s*$|\b(USD|EUR|GBP|CAD|MXN|JPY)\b")
    found = symbols.bfill(axis=1).iloc[:, 0].dropna().map(lambda s: _CURRENCIES.get(s, s)).unique()
    if len(found) > 1:
        report.block(
            file,
            column,
            "mixed_currency",
            ", ".join(sorted(found)),
            "The column holds more than one currency. Convert it to one.",
        )
    elif len(found):
        currencies[file] = found[0]
    bare = text.str.replace(r"[^0-9,.()\-]", "", regex=True)
    negative = bare.str.match(r"^\(.*\)$")  # accounting style (12.50)
    bare = bare.str.strip("()")
    comma = bare.str.contains(r",\d{1,2}$|\.\d{3},", regex=True)
    point = bare.str.contains(r"\.\d{1,2}$|\.\d{4,}$|,\d{3}\.", regex=True)
    if comma.any() and point.any():
        report.block(
            file,
            column,
            "mixed_decimal_style",
            f"{text[comma].iloc[0]} and {text[point].iloc[0]}",
            "Some numbers use a decimal comma, others a decimal point. Use one style.",
        )
    if comma.any():
        bare = bare.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
    else:
        bare = bare.str.replace(",", "", regex=False)
    letters = text.str.replace(r"USD|EUR|GBP|CAD|MXN|JPY", "", regex=True)
    wordy = letters.str.contains(r"[A-Za-z]{2,}", regex=True)
    values = pd.to_numeric(bare.where(~wordy), errors="coerce")
    values = values.where(~negative, -values).replace([np.inf, -np.inf], np.nan)
    return values, values.notna()


def _across_files(tables: dict[str, pd.DataFrame], report: _Report) -> dict[str, pd.DataFrame]:
    """Checks that need more than one row or file."""
    out = dict(tables)
    known = set(out["products"]["sku"])
    for name, frame in tables.items():
        if name == "products":
            continue
        unknown = ~frame["sku"].isin(known)
        report.add(
            name,
            "sku",
            "unknown_product",
            frame.loc[unknown, "sku"],
            "row rejected",
            "This product code is not in the products file.",
        )
        out[name] = frame[~unknown]

    sales = out["sales"]
    if "list_price" in sales:
        above = sales["unit_price"] > sales["list_price"] * 1.001
        report.add(
            "sales",
            "unit_price",
            "above_list",
            sales.loc[above, "unit_price"],
            "noted",
            "Charged more than list price. Kept, with the charged price as list price.",
        )
        out["sales"] = sales = sales.assign(
            list_price=sales["list_price"].where(~above, sales["unit_price"])
        )
    for name, column in (
        ("sales", "unit_price"),
        ("costs", "unit_cost"),
        ("prices", "list_price"),
        ("competitor_prices", "price"),
    ):
        if name in out:
            out[name] = _unusual_values(name, column, out[name], out["sales"], report)
    return out


def _unusual_values(
    name: str, column: str, frame: pd.DataFrame, sales: pd.DataFrame, report: _Report
) -> pd.DataFrame:
    """Compare each value with the product's usual one: catches boxes, cents and typing errors."""
    usual = frame.groupby("sku")[column].transform("median")
    if name != "sales":  # few rows per product: a price or cost can be judged by what we charge
        charged = frame["sku"].map(sales.groupby("sku")["unit_price"].median())
        usual = usual.where(frame.groupby("sku")[column].transform("size") >= 5, charged)
    ratio = (frame[column] / usual).fillna(1.0)
    ratio = np.maximum(ratio, 1 / ratio)
    error, unusual = ratio > UNIT_ERROR_RATIO, ratio.between(UNUSUAL_RATIO, UNIT_ERROR_RATIO)
    report.add(
        name,
        column,
        "implausible",
        frame.loc[error, column],
        "row rejected",
        f"More than {UNIT_ERROR_RATIO:.0f} times away from this product's usual value. "
        "Check the unit (piece or box) and the decimal point.",
    )
    report.add(
        name,
        column,
        "unusual",
        frame.loc[unusual, column],
        "noted",
        f"More than {UNUSUAL_RATIO:.0f} times away from this product's usual value. Kept.",
    )
    return frame[~error]


def safe_text(value: object) -> object:
    """Text that a spreadsheet program cannot mistake for a formula."""
    if isinstance(value, str) and re.match(r"^[=+\-@\t\r]", value):
        return "'" + value
    return value
