"""Command line entry point: ``pricepilot <command>``."""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from pricepilot.config import Settings, get_settings
from pricepilot.config.logging import configure_logging
from pricepilot.database.connection import get_engine, normalize_url

if TYPE_CHECKING:
    from pricepilot.onboarding.service import Preview


def _generate(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.services.pipeline import data_origin, generate_data

    if data_origin(get_engine()) is not None and not args.force:
        raise SystemExit("The database already holds data. Use --force to replace the demo data.")
    return generate_data(get_engine(), settings)


def _train(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.parallel import default_workers
    from pricepilot.services.training import train_models

    return train_models(get_engine(), settings.models_dir, workers=default_workers())


def _optimize(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.optimization import PricingPolicy
    from pricepilot.services.monitoring import detect_competitor_alerts, refresh_competitor_prices
    from pricepilot.services.recommendations import generate_recommendations

    engine = get_engine()
    feed = refresh_competitor_prices(engine, settings.seed)
    alerts = detect_competitor_alerts(engine)
    batch = generate_recommendations(engine, PricingPolicy(objective=args.objective), "cli")
    return {"feed": feed, "alerts": alerts, "recommendations": batch}


def _evaluate(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.services.pipeline import evaluate

    summary = evaluate(get_engine(), settings, quick=args.quick)
    baseline = summary[summary["scenario"] == "Baseline"].set_index("strategy")
    columns = ["contribution_change_pct", "ci_low", "ci_high", "units_change_pct"]
    print(baseline[columns].map("{:+.2%}".format).to_string())
    return None


def _report(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.reporting.pdf import write_executive_report
    from pricepilot.reporting.workbook import pricing_workbook
    from pricepilot.services.store import get_store

    store = get_store()
    pdf = write_executive_report(store, settings.artifacts_dir / "executive_report.pdf")
    workbook = settings.artifacts_dir / "pricing_review.xlsx"
    workbook.write_bytes(pricing_workbook(store))
    return {"pdf": str(pdf), "workbook": str(workbook)}


def _import(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.onboarding.checks import Options
    from pricepilot.onboarding.readers import UnreadableFileError, read_database, read_files
    from pricepilot.onboarding.service import Company, ImportBlockedError, import_data, preview

    mapping: dict[str, dict[str, str]] = {}
    for entry in args.map:
        target, separator, heading = entry.partition("=")
        file, dot, column = target.partition(".")
        if not (separator and dot):
            raise SystemExit(f"--map needs FILE.COLUMN=HEADING, not {entry!r}")
        mapping.setdefault(file, {})[column] = heading
    options = Options(mapping, args.day_first)
    try:
        if args.from_database:
            url = os.environ.get(args.from_database)
            if not url:
                raise SystemExit(f"Set the environment variable {args.from_database} first.")
            raw, source = read_database(normalize_url(url), args.schema), "PostgreSQL"
        elif args.files:
            raw, source = read_files(args.files), ", ".join(p.name for p in args.files)
        else:
            raise SystemExit("Name the files to import, or use --from-database.")
        checked = preview(raw, options)
        _print_preview(checked)
        if args.check_only:
            return "Nothing was stored."
        company = None
        if args.company:
            company = Company(args.company, args.payment_fee, args.return_rate)
        result = import_data(
            get_engine(), raw, settings.imports_dir, source=source, actor=args.actor,
            company=company, options=options,
        )  # fmt: skip
    except (UnreadableFileError, ImportBlockedError, FileNotFoundError) as exc:
        raise SystemExit(f"Not imported. {exc}") from exc
    return (
        f"Import {result['import_id']} is now the current data. Next: `pricepilot train`, then "
        "`pricepilot optimize`."
    )


def _print_preview(checked: Preview) -> None:
    issues = checked.data.issues
    print("Rows read: " + ", ".join(f"{k} {n:,}" for k, n in checked.data.rows_read.items()))
    for (file, effect, message), group in issues.groupby(["file", "effect", "message"], sort=False):
        where = "" if effect == "stops import" else f" ({len(group):,} rows, first: row "
        where += "" if effect == "stops import" else f"{group['row'].iloc[0]})"
        print(f"  {effect}: {file}. {message}{where}")
    if checked.readiness:
        print(f"Quality score: {checked.readiness.score} of 100")
        for item in checked.readiness.capabilities:
            print(f"  {item.status:<12}{item.analysis}. {item.reason}")
    for note in checked.notes:
        print(f"  note: {note}")


def _imports(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.onboarding.service import ImportBlockedError, restore_import
    from pricepilot.services.store import PostgresStore

    if args.restore is None:
        history = PostgresStore().load("data_imports")
        columns = ["import_id", "status", "source_name", "actor", "quality_score", "created_at"]
        return history[columns].to_string(index=False) if len(history) else "No imports yet."
    try:
        restore_import(get_engine(), settings.imports_dir, args.restore, args.actor)
    except ImportBlockedError as exc:
        raise SystemExit(str(exc)) from exc
    return f"Import {args.restore} is the current data again. Next: `pricepilot train`."


def _templates(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.onboarding.templates import template_workbook

    settings.artifacts_dir.mkdir(parents=True, exist_ok=True)
    path = settings.artifacts_dir / "import_template.xlsx"
    path.write_bytes(template_workbook())
    return str(path)


def _snapshot(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.services.store import PostgresStore, export_snapshot

    size = export_snapshot(PostgresStore(), settings.snapshot_dir)
    return {"directory": str(settings.snapshot_dir), "megabytes": round(size / 1e6, 2)}


def _query(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.database.queries import business_queries, run_query

    queries = business_queries()
    if args.name is None:
        return "\n".join(f"{name:<26}{query.question}" for name, query in queries.items())
    if args.name not in queries:
        raise SystemExit(f"Unknown query {args.name!r}. Run `pricepilot query` to list them.")
    return f"{queries[args.name].question}\n\n{run_query(get_engine(), args.name).to_string()}"


def _demo(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.services.pipeline import is_initialized

    if is_initialized(get_engine()) and not args.force:
        return "Demo data already present. Use --force to rebuild it."
    args.force = True  # an unfinished demo is safe to replace; company data is always refused
    for name, step in (("generate", _generate), ("train", _train), ("optimize", _optimize),
                       ("evaluate", _evaluate), ("report", _report)):  # fmt: skip
        started = time.perf_counter()
        step(settings, args)
        print(f"  {name:<9} done in {time.perf_counter() - started:5.1f}s", flush=True)
    return "Demo ready. Start the dashboard with `make run` or scripts/tasks.ps1 run."


COMMANDS: dict[str, tuple[Callable, str]] = {
    "generate": (_generate, "simulate the market and load PostgreSQL (replaces existing data)"),
    "train": (_train, "estimate elasticities and compare forecasting models"),
    "optimize": (_optimize, "refresh competitor prices and generate recommendations"),
    "evaluate": (_evaluate, "score against hidden truth and simulate pricing strategies"),
    "report": (_report, "write the two-page executive PDF and the Excel pricing workbook"),
    "templates": (_templates, "write an Excel template for your company's own data"),
    "import": (_import, "check and load your company's own data (CSV, Excel or PostgreSQL)"),
    "imports": (_imports, "list earlier imports, or restore one"),
    "snapshot": (_snapshot, "export the read-only extract used by the hosted demo"),
    "query": (_query, "run one of the business SQL queries, or list them"),
    "demo": (_demo, "run every step once, skipping if data already exists"),
}


def _import_options(command: argparse.ArgumentParser) -> None:
    add = command.add_argument
    add("files", nargs="*", type=Path, help="sales.csv, products.csv, ... or one Excel workbook")
    add("--check-only", action="store_true", help="report problems without storing anything")
    add("--company", help="company name shown in the reports")
    add("--payment-fee", type=float, default=0.025, help="share of revenue, for example 0.025")
    add("--return-rate", type=float, default=0.0, help="used when there is no returns file")
    add("--map", action="append", default=[], metavar="FILE.COLUMN=HEADING",
        help='for example --map "sales.quantity=Qty sold"')  # fmt: skip
    order = command.add_mutually_exclusive_group()
    order.add_argument("--day-first", action="store_true", default=None, help="03/04 is 3 April")
    order.add_argument("--month-first", dest="day_first", action="store_false")
    add("--from-database", metavar="VARIABLE",
        help="read from PostgreSQL; names the environment variable that holds its URL")  # fmt: skip
    add("--schema", default="public", help="database schema with the source tables or views")


def main(argv: list[str] | None = None) -> None:
    """Parse arguments and run one command."""
    parser = argparse.ArgumentParser(prog="pricepilot", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, (_, help_text) in COMMANDS.items():
        command = commands.add_parser(name, help=help_text)
        if name in ("evaluate", "demo"):
            command.add_argument("--quick", action="store_true", help="fewer simulation seeds")
        if name in ("generate", "demo"):
            command.add_argument("--force", action="store_true", help="rebuild existing data")
        if name == "import":
            _import_options(command)
        if name == "imports":
            command.add_argument("--restore", type=int, metavar="ID", help="use this import again")
        if name in ("import", "imports"):
            command.add_argument("--actor", default="cli", help="who does this, for the history")
        if name == "query":
            command.add_argument("name", nargs="?", help="for example price_volume_mix")
        if name in ("optimize", "demo"):
            command.add_argument(
                "--objective",
                default="profit",
                choices=["profit", "revenue", "volume", "reduce_inventory", "competitive"],
            )
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level if args.command != "demo" else "WARNING")
    logging.captureWarnings(True)
    outcome = COMMANDS[args.command][0](settings, args)
    if outcome is not None:
        print(outcome if isinstance(outcome, str) else json.dumps(outcome, indent=2, default=str))


if __name__ == "__main__":
    main()
