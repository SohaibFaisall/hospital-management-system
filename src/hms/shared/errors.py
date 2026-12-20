"""Domain errors and their mapping to HTTP responses."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class DomainError(Exception):
    status_code = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(DomainError):
    status_code = 404


class ConflictError(DomainError):
    status_code = 409


class BusinessRuleError(DomainError):
    """The request is well-formed but breaks a domain rule."""

    status_code = 422


class AuthenticationError(DomainError):
    """No valid identity: missing, expired, forged or foreign token."""

    status_code = 401


class PermissionDeniedError(DomainError):
    """A valid identity without the role this action needs."""

    status_code = 403


class ServiceUnavailableError(DomainError):
    """A dependency (such as the identity provider) can't be reached."""

    status_code = 503


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def handle_domain_error(_: Request, exc: DomainError) -> JSONResponse:
        # RFC 6750: a 401 tells the client which authentication scheme to use.
        headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
        if exc.status_code == 503:
            headers = {"Retry-After": "1"}  # transient: overload or an unreachable dependency
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": type(exc).__name__, "detail": exc.message},
            headers=headers,
        )
