"""Error model: every non-2xx response is ``{"error": {"code", "message", "details", "request_id"}}``.

This is the one place exceptions become responses: typed :class:`AppError` subclasses, request
validation and Starlette HTTP errors map to the envelope with a stable ``code`` and a human
``message`` (defaults in :mod:`app.messages`); anything else becomes a 500 ``internal_error`` whose
cause is logged and never sent (:mod:`app.request_context` answers those before Starlette can
re-raise them). ``request_id`` matches the ``X-Request-ID`` response header and the server logs.
"""

from __future__ import annotations

import http
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .logging import REQUEST_ID, REQUEST_ID_FIELD
from .messages import GENERIC_ERROR, INTERNAL_ERROR, VALIDATION_ERROR, error_message

log = logging.getLogger(__name__)


class AppError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.message = message or self.default_message()
        self.details = details
        self.headers = headers
        super().__init__(self.message)

    def default_message(self) -> str:
        return error_message(self.code)


class BadRequest(AppError):
    status_code = 400
    code = "bad_request"


class InvalidGeometry(AppError):
    status_code = 400
    code = "invalid_geometry"


class InvalidCalibration(AppError):
    status_code = 400
    code = "invalid_calibration"


class Unauthenticated(AppError):
    status_code = 401
    code = "unauthenticated"

    def __init__(self, message: str | None = None, **kw: Any) -> None:
        kw.setdefault("headers", {"WWW-Authenticate": "Bearer"})
        super().__init__(message, **kw)


class TokenExpired(Unauthenticated):
    code = "token_expired"


class Forbidden(AppError):
    status_code = 403
    code = "forbidden"


class StoreForbidden(Forbidden):
    code = "store_forbidden"


class IndividualReportsDisabled(Forbidden):
    code = "individual_reports_disabled"


class NotFound(AppError):
    status_code = 404
    code = "not_found"


class Conflict(AppError):
    status_code = 409
    code = "conflict"


class Duplicate(Conflict):
    code = "duplicate"


class InvalidTransition(Conflict):
    code = "invalid_transition"


class PayloadTooLarge(AppError):
    status_code = 413
    code = "payload_too_large"


class ValidationFailed(AppError):
    """422 with ``details`` = ``[{loc, msg}]`` for validation done outside FastAPI's parsing."""

    status_code = 422
    code = VALIDATION_ERROR


class RateLimited(AppError):
    status_code = 429
    code = "rate_limited"


class EdgeError(AppError):
    status_code = 502
    code = "edge_error"


class EdgeUnavailable(AppError):
    status_code = 503
    code = "edge_unavailable"


class LLMUnavailableError(AppError):
    status_code = 503
    code = "llm_unavailable"


class EdgeTimeout(AppError):
    status_code = 504
    code = "edge_timeout"


_STATUS_CODES = {
    400: "bad_request",
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    406: "not_acceptable",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    416: "range_not_satisfiable",
    422: VALIDATION_ERROR,
    429: "rate_limited",
    500: INTERNAL_ERROR,
    503: "service_unavailable",
}


def error_body(code: str, message: str, details: Any = None, request_id: str | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details, REQUEST_ID_FIELD: request_id}}


def request_id_of(request: Request) -> str | None:
    return getattr(request.state, REQUEST_ID_FIELD, None) or REQUEST_ID.get()


def internal_error_body(request_id: str | None) -> dict[str, Any]:
    return error_body(INTERNAL_ERROR, error_message(INTERNAL_ERROR), None, request_id)


def validation_details(errors: list[dict[str, Any]] | Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for err in errors:
        loc = [p if isinstance(p, (str, int)) else str(p) for p in err.get("loc", ())]
        msg = str(err.get("msg", "invalid value")).removeprefix("Value error, ")
        out.append({"loc": loc, "msg": msg})
    return out


def pydantic_error_messages(exc: ValidationError) -> list[str]:
    return [d["msg"] for d in validation_details(exc.errors())]


def validation_failed_from(exc: ValidationError, prefix: tuple[str | int, ...] = ("body",)) -> ValidationFailed:
    details = validation_details(exc.errors())
    for d in details:
        d["loc"] = [*prefix, *d["loc"]]
    message = details[0]["msg"] if details else error_message(VALIDATION_ERROR)
    return ValidationFailed(message, details=details)


def _http_message(code: str, exc: StarletteHTTPException) -> str:
    if not isinstance(exc.detail, str):
        return error_message(code)
    try:
        default_phrase = http.HTTPStatus(exc.status_code).phrase
    except ValueError:
        return exc.detail
    return error_message(code) if exc.detail == default_phrase else exc.detail


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            error_body(exc.code, exc.message, exc.details, request_id_of(request)), status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = validation_details(exc.errors())
        message = details[0]["msg"] if details else error_message(VALIDATION_ERROR)
        return JSONResponse(error_body(VALIDATION_ERROR, message, details, request_id_of(request)), status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, GENERIC_ERROR)
        return JSONResponse(
            error_body(code, _http_message(code, exc), None, request_id_of(request)),
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        # Last resort for failures outside RequestContextMiddleware (it answers everything inside).
        log.error("unhandled error outside the request middleware", exc_info=exc, extra={"method": request.method})
        return JSONResponse(internal_error_body(request_id_of(request)), status_code=500)
