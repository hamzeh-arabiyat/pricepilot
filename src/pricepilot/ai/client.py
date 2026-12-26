"""The Claude tool loop: bounded, budgeted, validated and grounded.

Any problem raises :class:`AIUnavailableError`; the caller then answers offline. Partial or
unverified model output is never returned.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import anthropic
from pydantic import BaseModel, ValidationError

from pricepilot.ai.grounding import unsupported_numbers
from pricepilot.ai.schemas import Answer, Usage
from pricepilot.ai.tools import TOOLS, UnknownToolError, as_tool_result, call_tool
from pricepilot.ai.usage import Ledger, add, cost_usd, usage_from_response
from pricepilot.config import Settings
from pricepilot.services.store import Store

logger = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
CHARACTERS_PER_TOKEN = 3  # conservative, used only for the pre-call budget check


class AIUnavailableError(RuntimeError):
    """A live answer could not be produced. The message is safe to show to users."""


@dataclass
class LiveResult[T: Answer]:
    """A validated, grounded answer with its provenance."""

    answer: T
    model: str
    usage: Usage
    sources: list[str] = field(default_factory=list)
    from_question: list[str] = field(default_factory=list)  # figures found only in the question


def tool_definitions() -> list[dict]:
    """Strict JSON schemas for every allowlisted function."""
    return [
        {
            "name": name,
            "description": tool.description,
            "strict": True,
            "input_schema": anthropic.transform_schema(tool.arguments),
        }
        for name, tool in TOOLS.items()
    ]


def build_client(settings: Settings) -> anthropic.Anthropic:
    """SDK client with the configured timeout and automatic retries for 429, 5xx and network."""
    if settings.anthropic_api_key is None:
        raise ValueError("set ANTHROPIC_API_KEY to use live AI")
    return anthropic.Anthropic(
        api_key=settings.anthropic_api_key.get_secret_value(),
        timeout=settings.ai_timeout_seconds,
        max_retries=settings.ai_max_retries,
    )


class ClaudeRunner:
    """Runs one question to completion."""

    def __init__(
        self, client: anthropic.Anthropic, store: Store, settings: Settings, ledger: Ledger
    ) -> None:
        self.client = client
        self.store = store
        self.settings = settings
        self.ledger = ledger
        self.tools = tool_definitions()

    def run[T: Answer](
        self,
        system: str,
        prompt: str,
        output: type[T],
        prompt_version: str,
        evidence: dict[str, dict] | None = None,
    ) -> LiveResult[T]:
        """Loop until Claude returns a valid, grounded ``output`` or a limit is reached.

        Args:
            evidence: Function results already included in the prompt, by function name.
        """
        messages: list[dict] = [{"role": "user", "content": prompt}]
        gathered: list[object] = [prompt, *(evidence or {}).values()]
        sources = list(evidence or {})
        usage, model = Usage(), self.settings.ai_model
        outcome, tool_rounds, resent, corrected = "error", 0, False, False
        try:
            while True:
                response = self._create(system, messages, output, usage.cost_usd)
                usage = add(usage, usage_from_response(response, self.settings.ai_model))
                model = response.model or model
                stop = response.stop_reason

                if stop == "tool_use":
                    tool_rounds += 1
                    if tool_rounds > self.settings.ai_max_tool_rounds + 1:
                        raise AIUnavailableError("the model kept requesting data")
                    messages.append({"role": "assistant", "content": response.content})
                    allowed = tool_rounds <= self.settings.ai_max_tool_rounds
                    results = [
                        self._execute(block, allowed, gathered, sources)
                        for block in response.content
                        if block.type == "tool_use"
                    ]
                    messages.append({"role": "user", "content": results})
                    continue
                if stop == "schema_enforcement_failed" and not resent:
                    resent = True
                    continue
                if stop == "refusal":
                    outcome = "refused"
                    raise AIUnavailableError("the model declined the request")
                if stop != "end_turn":
                    raise AIUnavailableError(f"the response was incomplete ({stop})")

                answer = self._parse(response, output)
                invented = unsupported_numbers(answer.text(), gathered)
                if not invented:
                    outcome = "ok"
                    repeated = unsupported_numbers(answer.text(), gathered[1:])
                    return LiveResult(answer, model, usage, list(dict.fromkeys(sources)), repeated)
                logger.warning("ungrounded figures", extra={"figures": invented[:10]})
                if corrected:
                    outcome = "ungrounded"
                    raise AIUnavailableError("the answer used figures that are not in the data")
                corrected = True
                messages.append({"role": "assistant", "content": response.content})
                messages.append({"role": "user", "content": _correction(invented)})
        except anthropic.APIError as exc:
            logger.warning("claude request failed", extra={"error": type(exc).__name__})
            raise AIUnavailableError(_describe(exc)) from exc
        finally:
            if usage.input_tokens or usage.output_tokens:
                self.ledger.record(model, prompt_version, usage, outcome)

    def _create(
        self, system: str, messages: list[dict], output: type[BaseModel], spent: float
    ) -> Any:
        self._check_budget(system, messages, spent)
        create: Any = self.client.beta.messages.create  # plain dicts instead of the SDK's types
        return create(
            model=self.settings.ai_model,
            max_tokens=self.settings.ai_max_output_tokens,
            system=system,
            messages=messages,
            tools=self.tools,
            output_config={
                "effort": self.settings.ai_effort,
                "format": {"type": "json_schema", "schema": anthropic.transform_schema(output)},
            },
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",  # a declined request is retried once on another Claude model
        )

    def _check_budget(self, system: str, messages: list[dict], spent: float) -> None:
        """Refuse a call whose worst case would exceed what is left of the daily budget.

        ``spent`` is the cost of this question so far, which the ledger does not hold yet.
        """
        characters = len(system) + len(str(self.tools)) + len(str(messages))
        worst = cost_usd(
            self.settings.ai_model,
            characters // CHARACTERS_PER_TOKEN,
            self.settings.ai_max_output_tokens,
        )
        if self.ledger.spent_today() + spent + worst > self.settings.ai_daily_budget_usd:
            raise AIUnavailableError("the daily AI budget is used up")

    def _execute(
        self, block: Any, allowed: bool, gathered: list[object], sources: list[str]
    ) -> dict:
        """Run one tool call. Failures go back to the model as errors, without internals."""
        reply: dict[str, Any] = {"type": "tool_result", "tool_use_id": block.id}
        if not allowed:
            return reply | {"content": "Call limit reached. Answer now.", "is_error": True}
        try:
            result = call_tool(self.store, block.name, block.input)
        except UnknownToolError:
            return reply | {"content": "Unknown function.", "is_error": True}
        except (LookupError, ValidationError) as exc:
            logger.info("tool call rejected", extra={"tool": block.name})
            return reply | {"content": f"Invalid request: {str(exc)[:500]}", "is_error": True}
        gathered.append(result)
        sources.append(block.name)
        return reply | {"content": as_tool_result(result)}

    @staticmethod
    def _parse[T: Answer](response: Any, output: type[T]) -> T:
        text = next((b.text for b in reversed(response.content) if b.type == "text"), "")
        try:
            return output.model_validate_json(text)
        except ValidationError as exc:
            raise AIUnavailableError("the response did not match the expected format") from exc


def _correction(invented: list[str]) -> str:
    listed = ", ".join(invented[:10])
    return (
        f"These figures in your answer do not appear in the function results: {listed}. Answer "
        "again. Use only figures from the results, rounded or as percentages, or leave them out."
    )


def _describe(exc: anthropic.APIError) -> str:
    if isinstance(exc, anthropic.RateLimitError):
        return "the Claude API rate limit was reached"
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "the Claude API rejected the credentials"
    if isinstance(exc, anthropic.APITimeoutError):
        return "the Claude API timed out"
    if isinstance(exc, anthropic.APIConnectionError):
        return "the Claude API could not be reached"
    return "the Claude API returned an error"
