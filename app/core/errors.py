"""Typed application errors mapped to HTTP statuses and MCP/CLI messages."""

from __future__ import annotations


class StudioError(Exception):
    """Base error. Serialised as {code, message, field}."""

    status = 400
    code = "error"

    def __init__(self, message: str, field: str | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field
        if code:
            self.code = code

    def to_dict(self) -> dict[str, str | None]:
        return {"code": self.code, "message": self.message, "field": self.field}


class AuthError(StudioError):
    status = 401
    code = "unauthorized"


class NotFoundError(StudioError):
    status = 404
    code = "not_found"


class ConflictError(StudioError):
    status = 409
    code = "conflict"


class PayloadTooLargeError(StudioError):
    status = 413
    code = "payload_too_large"


class UnsupportedMediaError(StudioError):
    status = 415
    code = "unsupported_media_type"


class ValidationFailed(StudioError):
    status = 422
    code = "validation_error"


class RateLimitedError(StudioError):
    status = 429
    code = "rate_limited"


class NotImplementedFeature(StudioError):
    status = 501
    code = "not_implemented"


class RenderTimeout(StudioError):
    status = 504
    code = "render_timeout"


class BlockedUrlError(ValidationFailed):
    code = "url_blocked"
