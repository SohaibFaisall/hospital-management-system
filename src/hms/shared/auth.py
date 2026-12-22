"""Authentication (who are you?) and authorisation (may you do this?).

Identity comes from Keycloak as a signed JWT access token. The API never sees a
password: it only checks the token's signature against Keycloak's public keys (JWKS),
plus its issuer, audience and expiry. Roles come from the token's realm roles.

Least privilege is the default: every route declares the roles allowed to use it.
An administrator manages wards, beds and staff, but cannot read patient records;
an auditor reads the audit log and nothing else; billing staff see accounts and
payments, not clinical records.
"""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Protocol

import jwt
from fastapi import Depends, Request
from fastapi.security import OAuth2AuthorizationCodeBearer

from hms.config import Settings
from hms.shared.errors import (
    AuthenticationError,
    PermissionDeniedError,
    ServiceUnavailableError,
)

ALGORITHMS = ["RS256"]
CLOCK_SKEW_SECONDS = 30


class Role(StrEnum):
    RECEPTIONIST = "receptionist"
    NURSE = "nurse"
    DOCTOR = "doctor"
    ADMIN = "admin"
    AUDITOR = "auditor"
    BILLING = "billing"


CLINICAL_STAFF = (Role.RECEPTIONIST, Role.NURSE, Role.DOCTOR)


@dataclass(frozen=True)
class Principal:
    """The authenticated caller."""

    username: str
    roles: frozenset[str]

    def has_any(self, roles: tuple[Role, ...]) -> bool:
        return not self.roles.isdisjoint(roles)


class TokenVerifier(Protocol):
    def verify(self, token: str) -> dict[str, Any]:
        """Return the token's claims, or raise AuthenticationError."""


class JwksTokenVerifier:
    """Verifies RS256 tokens against the identity provider's published keys.

    Keys are fetched once and cached; a token signed with a new key (after Keycloak
    rotates keys) triggers one refetch.
    """

    def __init__(self, jwks_url: str, issuer: str, audience: str) -> None:
        self._keys = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600, timeout=5)
        self._issuer = issuer
        self._audience = audience

    @classmethod
    def from_settings(cls, settings: Settings) -> "JwksTokenVerifier":
        return cls(settings.oidc_jwks_url, settings.oidc_issuer, settings.oidc_audience)

    def verify(self, token: str) -> dict[str, Any]:
        try:
            signing_key = self._keys.get_signing_key_from_jwt(token)
        except jwt.PyJWKClientConnectionError as exc:
            raise ServiceUnavailableError("Identity provider is unreachable") from exc
        except jwt.PyJWTError as exc:
            raise AuthenticationError("Invalid access token") from exc
        return decode(token, signing_key.key, self._issuer, self._audience)


def decode(token: str, key: Any, issuer: str, audience: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,  # never trust the token's own "alg" header
            issuer=issuer,
            audience=audience,
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Access token has expired") from exc
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid access token") from exc


def principal_from_claims(claims: dict[str, Any]) -> Principal:
    username = claims.get("preferred_username") or claims["sub"]
    roles = claims.get("realm_access", {}).get("roles", [])
    return Principal(username=str(username)[:100], roles=frozenset(roles))


# Declared as OAuth2 so the Swagger UI shows an "Authorize" button that logs in
# through Keycloak. auto_error=False: we raise our own 401 with a consistent body.
oauth2_scheme = OAuth2AuthorizationCodeBearer(
    authorizationUrl=Settings().oidc_authorization_url,
    tokenUrl=Settings().oidc_token_url,
    auto_error=False,
)


# The current request's bearer token, for calls made on the caller's behalf. Never log it.
request_token: ContextVar[str] = ContextVar("request_token", default="")


async def get_bearer_token(token: Annotated[str | None, Depends(oauth2_scheme)]) -> str | None:
    """Records the token. Async, because a value set in a sync dependency's worker thread
    is lost when the thread finishes; this one reaches the endpoint's thread."""
    request_token.set(token or "")
    return token


def get_principal(
    request: Request, token: Annotated[str | None, Depends(get_bearer_token)]
) -> Principal:
    if not token:
        raise AuthenticationError("Missing bearer token")
    verifier: TokenVerifier = request.app.state.token_verifier
    return principal_from_claims(verifier.verify(token))


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def require_roles(*allowed: Role) -> Callable[[Principal], Principal]:
    """Dependency factory: the caller must hold at least one of the given roles."""

    def check(principal: PrincipalDep) -> Principal:
        if not principal.has_any(allowed):
            needed = ", ".join(sorted(allowed))
            raise PermissionDeniedError(f"Requires one of these roles: {needed}")
        return principal

    return check


def allow(*roles: Role) -> list[Any]:
    """For route decorators: `@router.get(..., dependencies=allow(Role.DOCTOR))`."""
    return [Depends(require_roles(*roles))]
