"""Token prices, spend tracking and the daily budget."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import Engine, insert, text

from pricepilot.ai.schemas import Usage
from pricepilot.database.models import AIUsage

# US dollars per million tokens: input, output, cache read. Cache writes cost 1.25x input.
# Source: Anthropic price list, checked December 2026. Update when prices change.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-opus-5-6": (4.00, 20.00, 0.20),
    "claude-sonnet-5-6": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
HIGHEST = (10.00, 50.00, 1.00)  # assumed for any model not listed, so cost is never understated
CACHE_WRITE_MULTIPLE = 1.25


def cost_usd(
    model: str, fresh: int, output: int, cache_read: int = 0, cache_write: int = 0
) -> float:
    """Dollar cost of one call."""
    price_in, price_out, price_read = PRICES.get(model, HIGHEST)
    billed_input = fresh + cache_write * CACHE_WRITE_MULTIPLE
    return (billed_input * price_in + output * price_out + cache_read * price_read) / 1e6


def usage_from_response(response: Any, requested_model: str) -> Usage:
    """Total usage of one response, including attempts by a fallback model."""
    reported = response.usage
    attempts = getattr(reported, "iterations", None) or [reported]
    total = Usage()
    for attempt in attempts:
        model = getattr(attempt, "model", None) or response.model or requested_model
        fresh = attempt.input_tokens or 0
        output = attempt.output_tokens or 0
        read = getattr(attempt, "cache_read_input_tokens", 0) or 0
        written = getattr(attempt, "cache_creation_input_tokens", 0) or 0
        total = add(
            total,
            Usage(
                input_tokens=fresh + written,
                output_tokens=output,
                cache_read_tokens=read,
                cost_usd=cost_usd(model, fresh, output, read, written),
            ),
        )
    return total


def add(first: Usage, second: Usage) -> Usage:
    """Sum two usage records."""
    return Usage(**{k: getattr(first, k) + getattr(second, k) for k in Usage.model_fields})


class Ledger(Protocol):
    """Where spend is recorded."""

    def spent_today(self) -> float: ...

    def record(self, model: str, prompt_version: str, usage: Usage, outcome: str) -> None: ...


class DatabaseLedger:
    """Spend shared by every process that uses the database."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def spent_today(self) -> float:
        with self.engine.connect() as connection:
            return connection.execute(
                text(
                    "SELECT COALESCE(SUM(cost_usd), 0) FROM ai_usage "
                    "WHERE created_at >= date_trunc('day', now())"
                )
            ).scalar_one()

    def record(self, model: str, prompt_version: str, usage: Usage, outcome: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                insert(AIUsage).values(
                    model=model,
                    prompt_version=prompt_version,
                    outcome=outcome,
                    **usage.model_dump(),
                )
            )


class MemoryLedger:
    """Per-process spend, for deployments without a database."""

    def __init__(self) -> None:
        self.entries: list[tuple[str, float]] = []

    def spent_today(self) -> float:
        today = datetime.now(UTC).date().isoformat()
        return sum(cost for day, cost in self.entries if day == today)

    def record(self, model: str, prompt_version: str, usage: Usage, outcome: str) -> None:
        self.entries.append((datetime.now(UTC).date().isoformat(), usage.cost_usd))
