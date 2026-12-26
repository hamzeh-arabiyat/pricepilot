"""Read raw tables from CSV files, an Excel workbook or a PostgreSQL database.

Everything arrives as text, so nothing is guessed before the checks: product code 00123 keeps its
zeros and a date is interpreted once, by one rule.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, inspect, text

from pricepilot.onboarding.schema import SPEC, plain

MAX_BYTES = 500_000_000
MAX_ROWS = 5_000_000
_ENCODINGS = ("utf-8-sig", "cp1252")


class UnreadableFileError(ValueError):
    """The file cannot be used. The message says what to do about it."""


def kind_of(name: str) -> str | None:
    """Which of our files a file or worksheet name refers to, for example 'Sales 2026'."""
    words = plain(name)
    for wanted in sorted(SPEC, key=len, reverse=True):
        if plain(wanted) in words or plain(wanted).rstrip("s") in words.split():
            return wanted
    return {"stock": "inventory", "competitors": "competitor_prices", "items": "products"}.get(
        words
    )


def read_csv(data: bytes, name: str) -> pd.DataFrame:
    """Read a CSV with any common separator and encoding."""
    if len(data) > MAX_BYTES:
        raise UnreadableFileError(f"{name} is larger than {MAX_BYTES // 1_000_000} MB. Split it.")
    if b"\x00" in data[:4096]:
        raise UnreadableFileError(f"{name} is not a text file. Save it as CSV (UTF-8).")
    for encoding in _ENCODINGS:
        try:
            content = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise UnreadableFileError(f"{name} uses an unknown text encoding. Save it as CSV (UTF-8).")
    first = content.split("\n", 1)[0]
    if not first.strip():
        raise UnreadableFileError(f"{name} is empty or its first row has no headings.")
    separator = max(",;\t|", key=first.count)
    try:
        frame = pd.read_csv(
            io.StringIO(content),
            sep=separator,
            dtype=str,
            keep_default_na=False,
            quoting=csv.QUOTE_MINIMAL,
            nrows=MAX_ROWS + 1,
        )
    except (pd.errors.ParserError, csv.Error) as error:
        raise UnreadableFileError(
            f"{name} has rows with a different number of columns ({error}). "
            "Text that contains the separator must be in double quotes."
        ) from error
    return _tidy(frame, name)


def read_workbook(data: bytes, name: str) -> dict[str, pd.DataFrame]:
    """Read every worksheet whose name matches one of our files."""
    try:
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, dtype=object, engine="openpyxl")
    except Exception as error:
        raise UnreadableFileError(
            f"{name} cannot be opened as an Excel workbook. Save it as .xlsx without a password."
        ) from error
    found: dict[str, pd.DataFrame] = {}
    for sheet, frame in sheets.items():
        kind = kind_of(sheet)
        if kind is None or frame.empty:
            continue
        if kind in found:
            raise UnreadableFileError(f"{name} has two worksheets for {kind}. Keep one.")
        found[kind] = _tidy(frame.map(_cell_text), f"{name}, worksheet {sheet}")
    if not found:
        raise UnreadableFileError(
            f"{name} has no worksheet named like one of: {', '.join(SPEC)}. Rename the worksheets."
        )
    return found


def read_files(paths: list[Path]) -> dict[str, pd.DataFrame]:
    """Read files from disk. CSV files are recognised by name, for example sales.csv."""
    return read_uploads([(path.name, path.read_bytes()) for path in paths])


def read_uploads(files: list[tuple[str, bytes]]) -> dict[str, pd.DataFrame]:
    """Read (name, content) pairs into {kind: raw table}."""
    raw: dict[str, pd.DataFrame] = {}
    for name, data in files:
        suffix = Path(name).suffix.lower()
        if suffix in (".xlsx", ".xlsm"):
            tables = read_workbook(data, name)
        elif suffix in (".csv", ".txt", ".tsv"):
            kind = kind_of(Path(name).stem)
            if kind is None:
                raise UnreadableFileError(
                    f"The name {name} does not say what it holds. Call it one of: "
                    f"{', '.join(f'{k}.csv' for k in SPEC)}."
                )
            tables = {kind: read_csv(data, name)}
        else:
            raise UnreadableFileError(f"{name} is not a CSV or .xlsx file.")
        for kind, table in tables.items():
            if kind in raw:
                raise UnreadableFileError(f"More than one file holds {kind}. Provide one.")
            raw[kind] = table
    return raw


def read_database(url: str, schema: str = "public") -> dict[str, pd.DataFrame]:
    """Read tables or views named like our files. The connection cannot write."""
    engine = create_engine(url, connect_args={"options": "-c default_transaction_read_only=on"})
    try:
        inspector = inspect(engine)
        names = inspector.get_table_names(schema) + inspector.get_view_names(schema)
        found = {}
        quote = engine.dialect.identifier_preparer.quote
        for kind in SPEC:
            if kind in names:
                query = f"SELECT * FROM {quote(schema)}.{quote(kind)} LIMIT {MAX_ROWS + 1}"
                with engine.connect() as connection:
                    rows = connection.execute(text(query))
                    frame = pd.DataFrame(rows.fetchall(), columns=list(rows.keys()), dtype=object)
                found[kind] = _tidy(frame.map(_cell_text), f"table {kind}")
    finally:
        engine.dispose()
    if not found:
        raise UnreadableFileError(
            f"Schema {schema} has no table or view named like one of: {', '.join(SPEC)}. "
            "Create views with these names over your own tables."
        )
    return found


def _cell_text(value: object) -> str:
    """Spreadsheet cell as text: dates in ISO form, whole numbers without '.0'."""
    if value is None or value is pd.NaT or (isinstance(value, float) and value != value):
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _tidy(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    """Trim text, drop blank rows and refuse files that are too long or repeat a heading."""
    if len(frame) > MAX_ROWS:
        raise UnreadableFileError(f"{name} has more than {MAX_ROWS:,} rows. Split it by year.")
    frame.columns = [str(c).strip() for c in frame.columns]
    repeated = frame.columns[frame.columns.duplicated()]
    if len(repeated):
        raise UnreadableFileError(f"{name} has the heading '{repeated[0]}' more than once.")
    frame = frame.apply(lambda column: column.str.strip())
    frame.index = pd.RangeIndex(2, len(frame) + 2)  # row numbers as shown in a spreadsheet
    return frame[(frame != "").any(axis=1)]
