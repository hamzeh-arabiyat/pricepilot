"""Structured errors: every failure returns {"error": {code, message, request_id, details}}."""

from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from pricepilot.optimization.portfolio import InfeasiblePortfolioError
from pricepilot.services.recommendations import (
    InvalidTransitionError,
    RecommendationNotFoundError,
)

logger = logging.getLogger("pricepilot.api")

CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    411: "length_required",
    413: "too_large",
    422: "validation_error",
    429: "rate_limited",
    503: "unavailable",
}


def error_response(
    request: Request, status: int, message: str, details: object = None
) -> JSONResponse:
    """Build the one error shape used everywhere."""
    body = {
        "code": CODES.get(status, "internal_error"),
        "message": message,
        "request_id": getattr(request.state, "request_id", None),
        "details": jsonable_encoder(details),
    }
    return JSONResponse({"error": body}, status_code=status)


def register_error_handlers(app: FastAPI) -> None:
    """Map domain and framework exceptions to status codes."""

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return error_response(request, exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [
            {"field": ".".join(map(str, e["loc"])), "problem": e["msg"]} for e in exc.errors()
        ]
        return error_response(request, 422, "The request is not valid", problems)

    @app.exception_handler(RecommendationNotFoundError)
    async def missing(request: Request, exc: RecommendationNotFoundError) -> JSONResponse:
        return error_response(request, 404, str(exc))

    @app.exception_handler(InvalidTransitionError)
    async def conflict(request: Request, exc: InvalidTransitionError) -> JSONResponse:
        return error_response(request, 409, str(exc))

    @app.exception_handler(InfeasiblePortfolioError)
    async def infeasible(request: Request, exc: InfeasiblePortfolioError) -> JSONResponse:
        return error_response(request, 422, str(exc))

    @app.exception_handler(OperationalError)
    async def database_down(request: Request, exc: OperationalError) -> JSONResponse:
        logger.error("database unavailable", exc_info=exc)
        return error_response(request, 503, "The database is unavailable")

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.error("unhandled error", exc_info=exc)
        return error_response(request, 500, "Unexpected server error")
