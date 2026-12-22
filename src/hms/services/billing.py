"""The Billing service: uvicorn hms.services.billing:create_app --factory

It serves the billing API. The saga that reacts to admissions is not subscribed here: it
runs in `python -m hms.worker billing`, and this service's relay publishes what it writes.
"""

from fastapi import FastAPI

from hms.config import Settings, get_settings
from hms.modules.billing.api import router
from hms.modules.billing.service import seed_default_tariffs
from hms.services.app import create_service_app
from hms.shared.auth import TokenVerifier


def create_app(
    settings: Settings | None = None,
    token_verifier: TokenVerifier | None = None,
    *,
    run_relay: bool = True,
) -> FastAPI:
    settings = settings or get_settings()
    app = create_service_app("billing", [router], settings, token_verifier, run_relay=run_relay)
    if settings.auto_create_schema:  # throwaway databases; real ones are seeded by migrations
        with app.state.db.session_factory.begin() as session:
            seed_default_tariffs(session)
    return app
