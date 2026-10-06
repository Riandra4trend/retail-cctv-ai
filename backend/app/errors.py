"""Error model: every non-2xx response is ``{"error": {"code", "message", "details"}}``."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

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
        self.message = message or self.default_message()
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.details = details
        self.headers = headers
        super().__init__(self.message)

    def default_message(self) -> str:
        return self.code.replace("_", " ")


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
        super().__init__(message or "authentication required", **kw)


class TokenExpired(Unauthenticated):
    code = "token_expired"

    def __init__(self, message: str | None = None, **kw: Any) -> None:
        super().__init__(message or "the access token has expired", **kw)


class Forbidden(AppError):
    status_code = 403
    code = "forbidden"

    def default_message(self) -> str:
        return "you do not have permission to perform this action"


class StoreForbidden(Forbidden):
    code = "store_forbidden"

    def default_message(self) -> str:
        return "you do not have access to this store"


class IndividualReportsDisabled(Forbidden):
    code = "individual_reports_disabled"

    def default_message(self) -> str:
        return "individual-level employee reports are disabled by the organization's HR policy"


class NotFound(AppError):
    status_code = 404
    code = "not_found"

    def default_message(self) -> str:
        return "resource not found"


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
    code = "validation_error"


class RateLimited(AppError):
    status_code = 429
    code = "rate_limited"

    def default_message(self) -> str:
        return "too many requests; try again later"


class EdgeError(AppError):
    status_code = 502
    code = "edge_error"


class EdgeUnavailable(AppError):
    status_code = 503
    code = "edge_unavailable"

    def default_message(self) -> str:
        return "the store's edge box is offline or unreachable"


class LLMUnavailableError(AppError):
    status_code = 503
    code = "llm_unavailable"


class EdgeTimeout(AppError):
    status_code = 504
    code = "edge_timeout"

    def default_message(self) -> str:
        return "the store's edge box did not answer in time"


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
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details}}


def validation_details(errors: list[dict[str, Any]] | Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for err in errors:
        loc = [p if isinstance(p, (str, int)) else str(p) for p in err.get("loc", ())]
        msg = str(err.get("msg", "invalid value"))
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, ") :]
        out.append({"loc": loc, "msg": msg})
    return out


def pydantic_error_messages(exc: ValidationError) -> list[str]:
    return [d["msg"] for d in validation_details(exc.errors())]


def validation_failed_from(exc: ValidationError, prefix: tuple[str | int, ...] = ("body",)) -> ValidationFailed:
    details = validation_details(exc.errors())
    for d in details:
        d["loc"] = [*prefix, *d["loc"]]
    message = details[0]["msg"] if details else "validation error"
    return ValidationFailed(message, details=details)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            error_body(exc.code, exc.message, exc.details), status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = validation_details(exc.errors())
        message = details[0]["msg"] if details else "validation error"
        return JSONResponse(error_body("validation_error", message, details), status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, "error")
        message = exc.detail if isinstance(exc.detail, str) else code.replace("_", " ")
        if exc.status_code == 404 and message == "Not Found":
            message = "resource not found"
        return JSONResponse(
            error_body(code, message, None), status_code=exc.status_code, headers=getattr(exc, "headers", None)
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(error_body("internal_error", "internal server error", None), status_code=500)
