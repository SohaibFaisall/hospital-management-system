"""Application factory. Run with: uvicorn hms.main:create_app --factory --reload"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from zoneinfo import ZoneInfo

from anyio import to_thread
from fastapi import FastAPI

from hms.config import Settings, get_settings
from hms.modules.admissions.api import router as admissions_router
from hms.modules.audit import service as audit
from hms.modules.audit.api import router as audit_router
from hms.modules.billing import service as billing
from hms.modules.billing.api import router as billing_router
from hms.modules.patients.api import router as patients_router
from hms.modules.scheduling.api import router as scheduling_router
from hms.shared.auth import JwksTokenVerifier, TokenVerifier
from hms.shared.db import Database
from hms.shared.errors import register_error_handlers
from hms.shared.events import EventBus
from hms.shared.outbox import OutboxWriter
from hms.shared.relay import Relay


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

    database = Database(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout_seconds=settings.db_pool_timeout_seconds,
    )
    if settings.auto_create_schema:
        # In-memory test databases only. Real databases are managed by Alembic migrations.
        database.create_schema()
        with database.session_factory.begin() as session:
            billing.seed_default_tariffs(session)

    bus = create_event_bus(settings)
    relay = (
        Relay(database, settings.rabbitmq_url, poll_interval_ms=settings.outbox_poll_interval_ms)
        if run_relay and settings.audit_mode == "async"
        else None
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        to_thread.current_default_thread_limiter().total_tokens = settings.threadpool_size
        if relay is not None:
            relay.start()
        try:
            yield
        finally:
            if relay is not None:
                await to_thread.run_sync(relay.stop)  # may wait for a publish in flight

    app = FastAPI(
        lifespan=lifespan,
        title="Hospital Management System",
        version="0.1.0",
        description=(
            "Modular monolith for an architecture study. Synthetic data only.\n\n"
            "Click **Authorize** and sign in with a demo user (see the README)."
        ),
        swagger_ui_init_oauth={
            "clientId": settings.oidc_ui_client_id,
            "usePkceWithAuthorizationCodeGrant": True,
            "scopes": "openid profile",
        },
    )
    app.state.settings = settings
    app.state.db = database
    app.state.bus = bus
    app.state.relay = relay
    app.state.token_verifier = token_verifier or JwksTokenVerifier.from_settings(settings)

    register_error_handlers(app)
    app.include_router(patients_router)
    app.include_router(scheduling_router)
    app.include_router(admissions_router)
    app.include_router(billing_router)
    app.include_router(audit_router)

    @app.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
