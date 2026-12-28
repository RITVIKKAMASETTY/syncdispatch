"""Domain errors. The API maps these to HTTP responses."""
from __future__ import annotations


class DomainError(Exception):
    code = "DOMAIN_ERROR"
    http_status = 409

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}


class InvalidTransition(DomainError):
    code = "INVALID_TRANSITION"

    def __init__(self, kind: str, current: str, target: str):
        super().__init__(
            f"Cannot change {kind} from {current} to {target}.",
            details={"kind": kind, "from": current, "to": target},
        )


class NotFound(DomainError):
    code = "NOT_FOUND"
    http_status = 404


class ValidationFailed(DomainError):
    code = "VALIDATION_FAILED"
    http_status = 422


class Conflict(DomainError):
    code = "CONFLICT"
    http_status = 409


class Forbidden(DomainError):
    code = "FORBIDDEN"
    http_status = 403


class SafetyBlocked(DomainError):
    code = "SAFETY_BLOCKED"
    http_status = 409
