"""FastAPI application. Run with ``uvicorn api.main:app``."""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

from api.errors import error_response, register_error_handlers
from api.routers import assistant, catalog, pricing, workflows
from pricepilot import __version__
from pricepilot.config import get_settings
from pricepilot.config.logging import configure_logging

logger = logging.getLogger("pricepilot.api")

DESCRIPTION = """
Pricing analytics, demand forecasts and price recommendations for a **fictional** automotive and
motorcycle parts distributor, or for a company's own imported data. `/health` says which.

Reads are open. Endpoints that change data need an `X-API-Key` header and are switched off when
no key is configured. Approving a recommendation records a decision. It never changes a price in
any outside system.
"""
MAX_BODY_BYTES = 1_000_000
_REQUEST_ID = re.compile(r"[\w.-]{1,64}")


def create_app() -> FastAPI:
    """Build the application."""
    configure_logging(get_settings().log_level)
    app = FastAPI(title="PricePilot API", version=__version__, description=DESCRIPTION)
    register_error_handlers(app)
    for module in (catalog, pricing, assistant, workflows):
        app.include_router(module.router)

    @app.middleware("http")
    async def log_requests(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        supplied = request.headers.get("X-Request-ID", "")
        request_id = supplied if _REQUEST_ID.fullmatch(supplied) else uuid.uuid4().hex
        request.state.request_id = request_id
        started = time.perf_counter()
        length = request.headers.get("Content-Length", "0")
        if length.isdigit() and int(length) > MAX_BODY_BYTES:
            response: Response = error_response(request, 413, "The request is larger than 1 MB")
        elif "Transfer-Encoding" in request.headers:  # its size would be unknown until read
            response = error_response(request, 411, "Send the request with a Content-Length")
        else:
            response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "ms": round(1000 * (time.perf_counter() - started), 1),
            },
        )
        return response

    return app


app = create_app()
