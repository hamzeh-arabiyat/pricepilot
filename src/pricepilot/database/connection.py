"""Engine creation, including the zero-install embedded PostgreSQL used by the local demo."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine

from pricepilot.config import PROJECT_ROOT, get_settings

logger = logging.getLogger(__name__)
_embedded_servers: dict[Path, Any] = {}  # keeps servers alive for the life of the process


def normalize_url(url: str) -> str:
    """Point any PostgreSQL URL at the psycopg 3 driver."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def start_embedded_server(pgdata: Path) -> str:
    """Start (or join) an embedded PostgreSQL server and return its URL.

    The binaries come from the ``pixeltable-pgserver`` wheel. The server is shared between
    processes and stops when the last one exits.
    """
    try:
        import pixeltable_pgserver
    except ImportError as exc:
        raise RuntimeError(
            "PRICEPILOT_DATABASE_URL is not set and the embedded server is not installed. "
            "Run `uv sync --extra embedded` or start PostgreSQL with `docker compose up db`."
        ) from exc
    pgdata = pgdata.resolve()
    if pgdata not in _embedded_servers:
        pgdata.mkdir(parents=True, exist_ok=True)
        _embedded_servers[pgdata] = pixeltable_pgserver.get_server(pgdata, cleanup_mode="stop")
        logger.info("embedded PostgreSQL ready", extra={"pgdata": str(pgdata)})
    return normalize_url(_embedded_servers[pgdata].get_uri())


@lru_cache
def get_engine() -> Engine:
    """Return the shared engine for the configured database."""
    settings = get_settings()
    url = settings.database_url or start_embedded_server(settings.pgdata_dir)
    return create_engine(normalize_url(url), pool_pre_ping=True)


def migrate(engine: Engine, revision: str = "head") -> None:
    """Apply Alembic migrations up to ``revision``."""
    config = Config()
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)
