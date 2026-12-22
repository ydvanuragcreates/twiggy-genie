"""Domain errors raised by the service layer.

Services never import FastAPI or MCP. Each adapter maps these errors to its own
transport: REST turns them into HTTP responses, and MCP will turn them into tool errors.
`code` is a stable, machine-readable identifier; `message` is safe to show to users.
"""


class AppError(Exception):
    code: str = "error"
    http_status: int = 400

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}


class ValidationFailed(AppError):
    code = "validation_failed"
    http_status = 422


class AuthenticationFailed(AppError):
    code = "authentication_failed"
    http_status = 401


class Forbidden(AppError):
    code = "forbidden"
    http_status = 403


class NotFound(AppError):
    code = "not_found"
    http_status = 404


class Conflict(AppError):
    code = "conflict"
    http_status = 409


class RuleViolation(AppError):
    """A request that is well-formed but breaks a business or safety rule
    (allergen conflict, closed restaurant, invalid confirmation, ...). `code` says which."""

    code = "rule_violation"
    http_status = 409


class RateLimited(AppError):
    code = "rate_limited"
    http_status = 429
