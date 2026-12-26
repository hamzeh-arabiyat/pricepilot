"""Alembic environment. Reuses the caller's connection when one is supplied."""

from alembic import context

from pricepilot.database.connection import get_engine
from pricepilot.database.models import Base


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


supplied = context.config.attributes.get("connection")
if supplied is not None:
    _run(supplied)
else:
    with get_engine().begin() as conn:
        _run(conn)
