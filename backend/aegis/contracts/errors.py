"""Canonical AEGIS error codes and typed policy/backend exceptions."""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    """Stable error codes emitted across actions, policy gates, SSE events, and API responses."""

    INVALID_REQUEST = "invalid_request"
    UNSUPPORTED = "unsupported"
    DENIED = "denied"
    NEEDS_APPROVAL = "needs_approval"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    PRECONDITION_FAILED = "precondition_failed"
    VERIFICATION_FAILED = "verification_failed"
    CANNOT_VERIFY = "cannot_verify"
    MODEL_ERROR = "model_error"
    INTERNAL_ERROR = "internal_error"


class AegisError(RuntimeError):
    """Base typed exception carrying a stable `ErrorCode`."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class InvalidRequestError(AegisError):
    """Raised when schema, arguments, or URI/path validation fails."""

    def __init__(self, message: str) -> None:
        super().__init__(ErrorCode.INVALID_REQUEST, message)


class UnsupportedToolError(AegisError):
    """Raised when an unregistered or unsupported tool_id is requested."""

    def __init__(self, message: str) -> None:
        super().__init__(ErrorCode.UNSUPPORTED, message)


class ScopeViolationError(AegisError):
    """Raised when a path, app, domain, or protected resource exits user-confirmed scope."""

    def __init__(self, message: str) -> None:
        super().__init__(ErrorCode.DENIED, message)


class ApprovalError(AegisError):
    """Raised when an R2 approval token is missing, stale, expired, replayed, or invalid."""

    def __init__(self, message: str, *, code: ErrorCode = ErrorCode.DENIED) -> None:
        super().__init__(code, message)


class CancelledTaskError(AegisError):
    """Raised when execution observes an idempotent durable cancellation."""

    def __init__(self, message: str = "Task cancelled.") -> None:
        super().__init__(ErrorCode.CANCELLED, message)
