"""Typed errors (07 section 5) + FastAPI handlers producing exactly the 02 section 0.5 error body."""
from __future__ import annotations

from typing import Any

from common import logging as shlog

# code -> (http_status, retryable)
ERROR_CODES: dict[str, tuple[int, bool]] = {
    "VALIDATION_ERROR": (400, False), "AUTH_INVALID": (401, False), "AUTH_FORBIDDEN": (403, False),
    "NOT_FOUND": (404, False), "METHOD_NOT_ALLOWED": (405, False), "DB_CONFLICT": (409, False),
    "INVALID_STATE": (409, False), "SLOT_NOT_AVAILABLE": (409, False), "DUPLICATE_PATIENT": (409, False),
    "BED_OCCUPIED": (409, False), "ADMISSION_NOT_CANCELLABLE": (409, False),
    "INSUFFICIENT_STOCK": (409, False), "APPROVAL_EXPIRED": (409, False), "RULE_VIOLATION": (422, False),
    "IDEMPOTENCY_KEY_REUSED": (422, False), "PAYLOAD_TOO_LARGE": (413, False), "RATE_LIMITED": (429, True),
    "LLM_RATE_LIMIT": (429, True), "LLM_TIMEOUT": (504, True), "LLM_FILTERED": (422, False),
    "GUARDRAIL_BLOCKED": (422, False), "DEP_UNAVAILABLE": (503, True), "DEP_TIMEOUT": (504, True),
    "DB_ERROR": (500, True), "CONFIG_ERROR": (500, False), "INTERNAL_ERROR": (500, False),
    "EVENT_PUBLISH_FAILED": (500, True), "EVENT_DEAD_LETTER": (500, False), "EVENT_SCHEMA_INVALID": (500, False),
}


class AppError(Exception):
    """AppError("msg", details=..., code="INVALID_STATE")  (status looked up from ERROR_CODES)."""
    code: str = "INTERNAL_ERROR"
    status: int | None = None

    def __init__(self, message: str = "", details: Any = None, *, code: str | None = None,
                 status: int | None = None):
        super().__init__(message)
        if code:
            self.code = code
        self.message = message or self.code.replace("_", " ").lower()
        self.details = details
        if status is not None:
            self.status = status
        elif self.status is None or code:
            self.status = ERROR_CODES.get(self.code, (500, False))[0]
        self.retryable = ERROR_CODES.get(self.code, (500, False))[1]

    # 07 names
    @property
    def http_status(self) -> int:
        return int(self.status or 500)

    @property
    def detail(self) -> Any:
        return self.details


SHError = AppError


def _mk(name: str, code: str, doc: str = "") -> type[AppError]:
    return type(name, (AppError,), {"code": code, "status": ERROR_CODES[code][0], "__doc__": doc})


ValidationAppError = _mk("ValidationAppError", "VALIDATION_ERROR")
ValidationError = ValidationAppError
NotFoundError = _mk("NotFoundError", "NOT_FOUND")
ConflictError = _mk("ConflictError", "DB_CONFLICT")
InvalidStateError = _mk("InvalidStateError", "INVALID_STATE")
SlotNotAvailableError = _mk("SlotNotAvailableError", "SLOT_NOT_AVAILABLE")
DuplicatePatientError = _mk("DuplicatePatientError", "DUPLICATE_PATIENT")
BedOccupiedError = _mk("BedOccupiedError", "BED_OCCUPIED")
InsufficientStockError = _mk("InsufficientStockError", "INSUFFICIENT_STOCK")
RuleViolationError = _mk("RuleViolationError", "RULE_VIOLATION")
IdempotencyKeyReusedError = _mk("IdempotencyKeyReusedError", "IDEMPOTENCY_KEY_REUSED")
AuthInvalidError = _mk("AuthInvalidError", "AUTH_INVALID")
ForbiddenError = _mk("ForbiddenError", "AUTH_FORBIDDEN")
AuthForbiddenError = ForbiddenError
DepTimeoutError = _mk("DepTimeoutError", "DEP_TIMEOUT")
DepUnavailableError = _mk("DepUnavailableError", "DEP_UNAVAILABLE")
DependencyTimeoutError = DepTimeoutError
DependencyUnavailableError = DepUnavailableError
DatabaseError = _mk("DatabaseError", "DB_ERROR")
EventPublishError = _mk("EventPublishError", "EVENT_PUBLISH_FAILED")
EventDeadLetterError = _mk("EventDeadLetterError", "EVENT_DEAD_LETTER")
EventSchemaError = _mk("EventSchemaError", "EVENT_SCHEMA_INVALID")
LLMRateLimitError = _mk("LLMRateLimitError", "LLM_RATE_LIMIT")
LLMTimeoutError = _mk("LLMTimeoutError", "LLM_TIMEOUT")
LLMFilteredError = _mk("LLMFilteredError", "LLM_FILTERED")
GuardrailBlocked = _mk("GuardrailBlocked", "GUARDRAIL_BLOCKED")
GuardrailBlockedError = GuardrailBlocked
ApprovalExpired = _mk("ApprovalExpired", "APPROVAL_EXPIRED")
ApprovalExpiredError = ApprovalExpired
ConfigError = _mk("ConfigError", "CONFIG_ERROR")
InternalError = _mk("InternalError", "INTERNAL_ERROR")


def error_body(err: AppError, correlation_id: str | None = None) -> dict:
    return body(err.code, err.message, err.details, correlation_id)


def body(code: str, message: str, details: Any = None, correlation_id: str | None = None) -> dict:
    e: dict[str, Any] = {"code": code, "message": message,
                         "correlation_id": correlation_id or shlog.get_correlation_id()}
    if details is not None and code == "VALIDATION_ERROR":
        e["details"] = details
    elif details is not None:
        e["details"] = details
    return {"error": e}


def from_exception(exc: BaseException) -> AppError:
    if isinstance(exc, AppError):
        return exc
    try:
        from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
        if isinstance(exc, IntegrityError):
            return ConflictError("conflicting write")
        if isinstance(exc, (OperationalError, SQLAlchemyError)):
            return DatabaseError("database failure")
    except Exception:  # pragma: no cover
        pass
    return InternalError("unexpected error")


def validation_details(exc: Any) -> list[dict[str, str]]:
    out = []
    for e in exc.errors():
        loc = [str(x) for x in e.get("loc", ())]
        if loc and loc[0] in ("body", "query", "path", "header"):
            loc = loc[1:]
        out.append({"field": ".".join(loc), "issue": str(e.get("msg", "invalid"))})
    return out


def install_error_handlers(app: Any) -> None:
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse
    from starlette.exceptions import HTTPException as StarletteHTTPException

    log = shlog.get_logger("errors")

    def respond(status: int, payload: dict, headers: dict | None = None) -> JSONResponse:
        h = {"X-Correlation-Id": shlog.get_correlation_id()}
        h.update(headers or {})
        return JSONResponse(status_code=status, content=payload, headers=h)

    async def app_error(request, exc: AppError):
        (log.error if exc.http_status >= 500 else log.warning)(
            "error.raised", error_code=exc.code, status=exc.http_status, operation=f"{request.method} {request.url.path}")
        hdrs = {"Retry-After": "5"} if exc.code == "DEP_UNAVAILABLE" else None
        return respond(exc.http_status, error_body(exc), hdrs)

    async def validation(request, exc: RequestValidationError):
        return respond(400, body("VALIDATION_ERROR", "request validation failed", validation_details(exc)))

    async def http_exc(request, exc: StarletteHTTPException):
        s = exc.status_code
        code = {400: "VALIDATION_ERROR", 401: "AUTH_INVALID", 403: "AUTH_FORBIDDEN", 404: "NOT_FOUND",
                405: "METHOD_NOT_ALLOWED", 413: "PAYLOAD_TOO_LARGE", 429: "RATE_LIMITED",
                503: "DEP_UNAVAILABLE", 504: "DEP_TIMEOUT"}.get(s, "INTERNAL_ERROR" if s >= 500 else "VALIDATION_ERROR")
        msg = {404: "resource not found", 405: "method not allowed"}.get(s, "request failed")
        return respond(s, body(code, msg), dict(exc.headers or {}))

    async def unhandled(request, exc: Exception):
        err = from_exception(exc)
        log.error("error.raised", error_code=err.code, status=err.http_status, exc=exc)
        return respond(err.http_status, error_body(err))

    app.add_exception_handler(AppError, app_error)
    app.add_exception_handler(RequestValidationError, validation)
    app.add_exception_handler(StarletteHTTPException, http_exc)
    app.add_exception_handler(Exception, unhandled)
