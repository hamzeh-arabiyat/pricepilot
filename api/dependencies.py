"""Shared request dependencies: data access, authentication and pagination."""

from __future__ import annotations

import secrets
from typing import Annotated

import pandas as pd
from fastapi import Depends, HTTPException, Query, Security
from fastapi.security import APIKeyHeader
from sqlalchemy import Engine

from pricepilot.ai.assistant import Assistant, get_assistant
from pricepilot.config import Settings, get_settings
from pricepilot.services.store import PostgresStore, Store, get_store
from pricepilot.services.training import json_safe

api_key_header = APIKeyHeader(
    name="X-API-Key", auto_error=False, description="Required by endpoints that change data."
)


def require_api_key(
    settings: Annotated[Settings, Depends(get_settings)],
    provided: Annotated[str | None, Security(api_key_header)] = None,
) -> None:
    """Reject the request unless the key matches. Without a configured key, writes stay off."""
    if settings.api_key is None:
        raise HTTPException(403, "Writes are disabled: PRICEPILOT_API_KEY is not configured")
    expected = settings.api_key.get_secret_value()
    if provided is None or not secrets.compare_digest(provided.encode(), expected.encode()):
        raise HTTPException(401, "Missing or invalid X-API-Key header")


def writable_engine(
    store: Annotated[Store, Depends(get_store)], _: Annotated[None, Depends(require_api_key)]
) -> Engine:
    """Database engine for an authenticated write. Not available in the read-only demo."""
    if not isinstance(store, PostgresStore):
        raise HTTPException(403, "This deployment is a read-only demo")
    return store.engine


StoreDep = Annotated[Store, Depends(get_store)]
AssistantDep = Annotated[Assistant, Depends(get_assistant)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
EngineDep = Annotated[Engine, Depends(writable_engine)]


class Pagination:
    """``limit`` and ``offset`` query parameters."""

    def __init__(
        self,
        limit: Annotated[int, Query(ge=1, le=500, description="Rows to return")] = 50,
        offset: Annotated[int, Query(ge=0, description="Rows to skip")] = 0,
    ) -> None:
        self.limit, self.offset = limit, offset

    def apply(self, frame: pd.DataFrame) -> dict[str, object]:
        """Slice a frame into the standard page envelope."""
        page = frame.iloc[self.offset : self.offset + self.limit]
        return {
            "total": len(frame),
            "limit": self.limit,
            "offset": self.offset,
            "items": json_safe(page),
        }


PageDep = Annotated[Pagination, Depends()]
