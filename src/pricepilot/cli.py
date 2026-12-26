"""Command line entry point: ``pricepilot <command>``."""

from __future__ import annotations

import argparse
import json
import logging
import time
from collections.abc import Callable

from pricepilot.config import Settings, get_settings
from pricepilot.config.logging import configure_logging
from pricepilot.database.connection import get_engine


def _generate(settings: Settings, args: argparse.Namespace) -> object:
    from pricepilot.services.pipeline import generate_data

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
    from pricepilot.services.store import get_store

    return str(write_executive_report(get_store(), settings.artifacts_dir / "executive_report.pdf"))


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
    "report": (_report, "write the two-page executive PDF"),
    "snapshot": (_snapshot, "export the read-only extract used by the hosted demo"),
    "query": (_query, "run one of the business SQL queries, or list them"),
    "demo": (_demo, "run every step once, skipping if data already exists"),
}


def main(argv: list[str] | None = None) -> None:
    """Parse arguments and run one command."""
    parser = argparse.ArgumentParser(prog="pricepilot", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, (_, help_text) in COMMANDS.items():
        command = commands.add_parser(name, help=help_text)
        if name in ("evaluate", "demo"):
            command.add_argument("--quick", action="store_true", help="fewer simulation seeds")
        if name == "demo":
            command.add_argument("--force", action="store_true", help="rebuild existing data")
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
