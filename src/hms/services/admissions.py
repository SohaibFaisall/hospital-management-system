"""The Admissions service: uvicorn hms.services.admissions:create_app --factory"""

from fastapi import FastAPI

from hms.config import Settings, get_settings
from hms.modules.admissions.api import router
from hms.services.app import create_service_app
from hms.shared.auth import TokenVerifier


def create_app(
    settings: Settings | None = None,
    token_verifier: TokenVerifier | None = None,
    *,
    run_relay: bool = True,
) -> FastAPI:
    return create_service_app(
        "admissions",
        [router],
        settings or get_settings(),
        token_verifier,
        run_relay=run_relay,
        uses_directory=True,
    )
