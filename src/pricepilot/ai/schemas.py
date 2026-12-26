"""Structured output the model must return, and the envelope the API adds around it."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Answer(BaseModel):
    """Anything the assistant returns: its prose can be checked for unsupported figures."""

    def text(self) -> str:
        raise NotImplementedError


class AssistantAnswer(Answer):
    """A pricing answer an analyst can act on."""

    model_config = ConfigDict(extra="forbid")

    headline: str = Field(description="The answer in one sentence")
    summary: str = Field(description="Two to four sentences of explanation")
    key_points: list[str] = Field(description="Up to five supporting facts, each with a figure")
    risks: list[str] = Field(description="Up to three risks or caveats")
    next_steps: list[str] = Field(description="Up to three actions for the pricing team")

    def text(self) -> str:
        """All prose joined, for grounding checks."""
        parts = [self.headline, self.summary, *self.key_points, *self.risks, *self.next_steps]
        return "\n".join(parts)


class WeeklyReport(Answer):
    """The weekly executive pricing report."""

    model_config = ConfigDict(extra="forbid")

    headline: str = Field(description="The week in one sentence")
    performance: str = Field(description="Revenue, margin and volume against prior periods")
    margin_drivers: str = Field(description="What moved margin: price, cost and mix")
    competitor_activity: str = Field(description="Important competitor moves and their effect")
    recommendations: str = Field(description="What the optimizer proposes and the expected effect")
    risks: list[str] = Field(description="Up to four business risks")
    decisions_needed: list[str] = Field(description="Up to three decisions for management")

    def text(self) -> str:
        parts = [
            self.headline,
            self.performance,
            self.margin_drivers,
            self.competitor_activity,
            self.recommendations,
            *self.risks,
            *self.decisions_needed,
        ]
        return "\n".join(parts)


class Usage(BaseModel):
    """Tokens and cost of the live calls behind one response."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0


class Envelope[T: Answer](BaseModel):
    """An answer plus where it came from."""

    mode: Literal["live", "offline"]
    label: str
    answer: T
    sources: list[str] = Field(description="Allowlisted functions whose results were used")
    prompt_version: str
    question: str | None = Field(None, description="The question answered, follow-ups completed")
    read_as: str | None = Field(None, description="How the offline rules understood the question")
    model: str | None = None
    cached: bool = False
    fallback_reason: str | None = None
    usage: Usage = Field(default_factory=Usage)
