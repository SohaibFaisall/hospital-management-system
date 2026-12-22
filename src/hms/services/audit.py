"""The Audit service: uvicorn hms.services.audit:create_app --factory"""

from fastapi import FastAPI

from hms.config import Settings, get_settings
from hms.modules.audit.api import router
from hms.services.app import create_service_app
from hms.shared.auth import TokenVerifier


def create_app(
    settings: Settings | None = None,
    token_verifier: TokenVerifier | None = None,
    *,
    run_relay: bool = True,
) -> FastAPI:
    return create_service_app(
        "audit", [router], settings or get_settings(), token_verifier, run_relay=run_relay
    )
