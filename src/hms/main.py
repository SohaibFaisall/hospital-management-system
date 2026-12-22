"""Application factory. Run with: uvicorn hms.main:create_app --factory --reload"""

from zoneinfo import ZoneInfo

from fastapi import FastAPI

from hms.config import Settings, get_settings
from hms.modules.admissions.api import router as admissions_router
from hms.modules.audit import service as audit
from hms.modules.audit.api import router as audit_router
from hms.modules.billing import service as billing
from hms.modules.billing.api import router as billing_router
from hms.modules.patients.api import router as patients_router
from hms.modules.scheduling.api import router as scheduling_router
from hms.shared.application import create_application, create_database, create_relay
from hms.shared.auth import TokenVerifier
from hms.shared.events import EventBus
from hms.shared.outbox import OutboxWriter


def create_event_bus(settings: Settings) -> EventBus:
    """The in-process bus with every subscriber wired: shared by the API and batch tools."""
    bus = EventBus()
    if settings.audit_mode == "async":
        # The audit entry is written later by the worker; billing stays synchronous.
        bus.subscribe_all(OutboxWriter("monolith"))
    else:
        audit.register(bus, settings.audit_lock_timeout_ms)
    billing.BillingSaga(
        bus, settings.billing_currency, ZoneInfo(settings.hospital_timezone)
    ).register()
    return bus


def create_app(
    settings: Settings | None = None,
    token_verifier: TokenVerifier | None = None,
    *,
    run_relay: bool = True,
) -> FastAPI:
    """`token_verifier` lets tests sign their own tokens instead of running Keycloak.

    In async audit mode every process runs an outbox relay (`run_relay`); tests turn it off
    and drain the outbox themselves. The relays' leader lock keeps one publisher per database.
    """
    settings = settings or get_settings()

    database = create_database(settings)
    if settings.auto_create_schema:
        with database.session_factory.begin() as session:
            billing.seed_default_tariffs(session)

    bus = create_event_bus(settings)
    relay = (
        create_relay(database, settings) if run_relay and settings.audit_mode == "async" else None
    )

    return create_application(
        settings=settings,
        database=database,
        bus=bus,
        relay=relay,
        token_verifier=token_verifier,
        routers=[
            patients_router,
            scheduling_router,
            admissions_router,
            billing_router,
            audit_router,
        ],
        title="Hospital Management System",
        description="Modular monolith for an architecture study. Synthetic data only.",
    )
