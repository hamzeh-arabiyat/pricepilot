"""AI assistant and weekly report."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Security
from pydantic import BaseModel, ConfigDict, Field

from api.dependencies import SettingsDep, api_key_header, require_api_key
from pricepilot.ai.assistant import MAX_QUESTION, Assistant, get_assistant
from pricepilot.ai.schemas import AssistantAnswer, Envelope, WeeklyReport

router = APIRouter()

AssistantDep = Annotated[Assistant, Depends(get_assistant)]


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(
        min_length=3, max_length=MAX_QUESTION, examples=["Why did gross margin change?"]
    )


def key_required_when_live(
    assistant: AssistantDep,
    settings: SettingsDep,
    provided: Annotated[str | None, Security(api_key_header)] = None,
) -> Assistant:
    """Live answers cost money, so they need the API key. Offline answers are open."""
    if assistant.live:
        require_api_key(settings, provided)
    return assistant


AuthorizedAssistant = Annotated[Assistant, Depends(key_required_when_live)]


@router.post("/assistant/query", tags=["assistant"], responses={401: {}, 403: {}})
def query(assistant: AuthorizedAssistant, body: Question) -> Envelope[AssistantAnswer]:
    """Answer a pricing question. ``mode`` says whether Claude or the offline template replied."""
    return assistant.ask(body.question)


@router.get("/reports/weekly", tags=["assistant"], responses={401: {}, 403: {}})
def weekly_report(assistant: AuthorizedAssistant) -> Envelope[WeeklyReport]:
    """The weekly executive pricing report."""
    return assistant.weekly_report()
