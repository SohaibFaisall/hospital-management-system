"""Settings that are derived rather than set."""

from hms.config import Settings


def test_jwks_url_is_derived_from_the_issuer_when_unset():
    settings = Settings(oidc_issuer="http://idp.example/realms/hms", oidc_jwks_url="")
    assert settings.oidc_jwks_url == "http://idp.example/realms/hms/protocol/openid-connect/certs"


def test_explicit_jwks_url_is_kept():
    settings = Settings(
        oidc_issuer="http://127.0.0.1:8080/realms/hms",
        oidc_jwks_url="http://keycloak:8080/realms/hms/protocol/openid-connect/certs",
    )
    assert settings.oidc_jwks_url == "http://keycloak:8080/realms/hms/protocol/openid-connect/certs"
