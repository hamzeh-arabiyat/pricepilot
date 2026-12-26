"""Preview, import and restore a company's own data.

An import is all or nothing: every table changes in one transaction. The accepted rows of each
import are kept as files, so an earlier import can be restored exactly.
"""

from __future__ import annotations

import json
import logging
import shutil
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd
from sqlalchemy import Connection, Engine, insert, select, text, update

from pricepilot.data.ingest import LOAD_ORDER, upsert
from pricepilot.database.connection import migrate
from pricepilot.database.models import BusinessSettings, DataImport
from pricepilot.database.queries import create_views
from pricepilot.onboarding.checks import CheckedData, Options, check
from pricepilot.onboarding.convert import to_source_tables
from pricepilot.onboarding.readiness import Readiness, assess
from pricepilot.services.recommendations import close_pending

logger = logging.getLogger(__name__)

# Everything that an import replaces. Products, regions and suppliers stay, because earlier
# forecasts and approved prices refer to them.
_REPLACED = (
    "transaction_items", "transactions", "customers", "returns", "competitor_alerts",
    "competitor_prices", "competitors", "inventory_snapshots", "product_prices",
    "promotion_products", "promotions", "data_quality_issues",
)  # fmt: skip
_NAMED = {
    "products": ("sku", "product_id"),
    "categories": ("category_name", "category_id"),
    "suppliers": ("supplier_name", "supplier_id"),
    "regions": ("region_name", "region_id"),
}


class ImportBlockedError(ValueError):
    """The data cannot be imported as it is. The message lists what to change."""


@dataclass(frozen=True)
class Company:
    """Facts about the business that no file contains."""

    name: str = "My company"
    payment_fee_rate: float = 0.025
    default_return_rate: float = 0.0


@dataclass(frozen=True)
class Preview:
    """What an import would do. Nothing has been stored yet."""

    data: CheckedData
    readiness: Readiness | None  # None while something blocks the import
    row_counts: dict[str, int]
    notes: list[str]

    @property
    def problems(self) -> list[str]:
        """Everything that must be solved first, in plain words."""
        return self.data.blockers["message"].drop_duplicates().tolist()


def preview(
    raw: dict[str, pd.DataFrame], options: Options | None = None, today: pd.Timestamp | None = None
) -> Preview:
    """Check raw tables and report what they support, without touching the database."""
    data = check(raw, options or Options(), today or pd.Timestamp.today().normalize())
    if len(data.blockers):
        return Preview(data, None, {}, [])
    readiness = assess(data)
    if not readiness.can_price:
        return Preview(data, readiness, {}, [])
    tables, notes = to_source_tables(data)
    return Preview(data, readiness, {name: len(t) for name, t in tables.items()}, notes)


def import_data(
    engine: Engine,
    raw: dict[str, pd.DataFrame],
    folder: Path,
    *,
    source: str,
    actor: str,
    company: Company | None = None,
    options: Options | None = None,
    today: pd.Timestamp | None = None,
) -> dict[str, object]:
    """Check the data and make it the current data. Replaces the previous import completely.

    Args:
        raw: Text tables by file name, from :mod:`pricepilot.onboarding.readers`.
        company: Name and rates. Without it the previous import's settings are kept.
        folder: Where the accepted rows are kept for a later restore.

    Raises:
        ImportBlockedError: Something must be corrected or decided first.
    """
    checked = preview(raw, options, today)
    readiness = checked.readiness
    if checked.problems or readiness is None:
        raise ImportBlockedError(" ".join(checked.problems))
    if not readiness.can_price:
        reasons = [c.reason for c in readiness.capabilities if c.status == "unavailable"]
        raise ImportBlockedError(" ".join(reasons))
    migrate(engine)
    with engine.begin() as connection:
        _lock(connection)
        _refuse_to_mix_with_demo(connection)
        connection.execute(
            update(DataImport).where(DataImport.status == "active").values(status="superseded")
        )
        import_id = connection.execute(
            insert(DataImport)
            .values(
                source_name=source[:120],
                actor=actor[:80],
                status="active",
                quality_score=readiness.score,
                report=_report(checked, readiness),
                directory="",
            )
            .returning(DataImport.import_id)
        ).scalar_one()
        directory = folder / f"import_{import_id:04d}"
        try:
            company = company or _current_company(connection)
            _save(checked.data, company, directory)
            notes = _replace_facts(connection, checked.data, actor, f"import {import_id}")
            _save_company(connection, company, checked.data.currency)
            connection.execute(
                update(DataImport)
                .where(DataImport.import_id == import_id)
                .values(directory=directory.name)
            )
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
    create_views(engine)
    logger.info("data imported", extra={"import_id": import_id, "source": source})
    return {
        "import_id": import_id,
        "quality_score": readiness.score,
        "rows": checked.row_counts,
        "rows_rejected": checked.data.rejected,
        "notes": notes,
    }


def restore_import(engine: Engine, folder: Path, import_id: int, actor: str) -> dict[str, object]:
    """Make an earlier import the current data again, for example after importing a wrong file."""
    with engine.begin() as connection:
        _lock(connection)
        wanted = connection.execute(
            select(DataImport.status, DataImport.directory).where(DataImport.import_id == import_id)
        ).one_or_none()
        if wanted is None:
            raise ImportBlockedError(f"There is no import {import_id}.")
        if wanted.status == "active":
            raise ImportBlockedError(f"Import {import_id} is already in use.")
        data, company = _read_saved(folder / wanted.directory)
        notes = _replace_facts(connection, data, actor, f"restored import {import_id}")
        _save_company(connection, company, data.currency)
        connection.execute(
            update(DataImport).where(DataImport.status == "active").values(status="rolled_back")
        )
        connection.execute(
            update(DataImport).where(DataImport.import_id == import_id).values(status="active")
        )
    create_views(engine)
    logger.info("import restored", extra={"import_id": import_id})
    return {"import_id": import_id, "notes": notes}


def _lock(connection: Connection) -> None:
    connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('data_imports'))"))


def _refuse_to_mix_with_demo(connection: Connection) -> None:
    """The demo and a company's data must never share a database."""
    origin = connection.execute(select(BusinessSettings.origin)).scalar_one()
    has_products = connection.execute(text("SELECT EXISTS (SELECT 1 FROM products)")).scalar_one()
    if origin == "synthetic" and has_products:
        raise ImportBlockedError(
            "This database holds the demo data. Create an empty database for your company and "
            "point PRICEPILOT_DATABASE_URL to it."
        )


def _replace_facts(connection: Connection, data: CheckedData, actor: str, why: str) -> list[str]:
    known = {
        table: {
            row[0]: row[1] for row in connection.execute(text(f"SELECT {name}, {key} FROM {table}"))
        }
        for table, (name, key) in _NAMED.items()
    }
    tables, notes = to_source_tables(data, known)
    close_pending(connection, actor, f"Data changed: {why}")
    for name in _REPLACED:
        connection.execute(text(f"DELETE FROM {name}"))
    for name in LOAD_ORDER:
        if name in tables:
            upsert(connection, name, tables[name])
    issues = data.issues[data.issues["effect"] == "row rejected"]
    records = pd.DataFrame(
        {
            "table_name": issues["file"],
            "rule": issues["rule"],
            "record_key": "row " + issues["row"].astype(str) + " " + issues["column"].astype(str),
            "observed_value": issues["value"].astype(str).str.slice(0, 200),
        }
    )
    upsert(connection, "data_quality_issues", records, ["table_name", "rule", "record_key"])
    return notes


def _current_company(connection: Connection) -> Company:
    """Settings of the previous import, or the defaults before the first one."""
    row = connection.execute(select(BusinessSettings.__table__)).mappings().one()
    if row["origin"] == "synthetic":
        return Company()
    return Company(
        row["company_name"], float(row["payment_fee_rate"]), float(row["default_return_rate"])
    )


def _save_company(connection: Connection, company: Company, currency: str | None) -> None:
    connection.execute(
        update(BusinessSettings).values(
            origin="business",
            company_name=company.name[:80],
            currency=currency or "USD",
            payment_fee_rate=company.payment_fee_rate,
            default_return_rate=company.default_return_rate,
        )
    )


def _report(checked: Preview, readiness: Readiness) -> dict[str, object]:
    """Summary kept in the import history."""
    issues = checked.data.issues
    return json.loads(
        json.dumps(
            {
                "rows_read": checked.data.rows_read,
                "rows_loaded": checked.row_counts,
                "rows_rejected": checked.data.rejected,
                "issues": dict(Counter(issues["rule"])),
                "score_parts": readiness.parts,
                "facts": readiness.facts,
                "capabilities": [asdict(c) for c in readiness.capabilities],
                "notes": checked.notes,
                "mapping": checked.data.mapping,
            },
            default=str,
        )
    )


def _save(data: CheckedData, company: Company, directory: Path) -> None:
    directory.mkdir(parents=True)
    for name, table in data.tables.items():
        table.to_parquet(directory / f"{name}.parquet", index=False)
    data.issues.astype(str).to_parquet(directory / "issues.parquet", index=False)
    details = {
        "company": asdict(company),
        "mapping": data.mapping,
        "rows_read": data.rows_read,
        "currency": data.currency,
    }
    (directory / "import.json").write_text(json.dumps(details, indent=2), encoding="utf-8")


def _read_saved(directory: Path) -> tuple[CheckedData, Company]:
    if not (directory / "import.json").exists():
        raise ImportBlockedError(f"The files of this import are missing: {directory}")
    details = json.loads((directory / "import.json").read_text(encoding="utf-8"))
    tables = {p.stem: pd.read_parquet(p) for p in directory.glob("*.parquet")}
    issues = tables.pop("issues")
    company = Company(**details.pop("company"))
    return CheckedData(tables, issues=issues, **details), company
