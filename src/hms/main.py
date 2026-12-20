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


def create_event_bus(settings: Settings) -> EventBus:
    """The in-process bus with every subscriber wired: shared by the API and batch tools."""
    bus = EventBus()
    audit.register(bus, settings.audit_lock_timeout_ms)
    billing.BillingSaga(
        bus, settings.billing_currency, ZoneInfo(settings.hospital_timezone)
    ).register()
    return bus


def create_app(
    settings: Settings | None = None, token_verifier: TokenVerifier | None = None
) -> FastAPI:
    """`token_verifier` lets tests sign their own tokens instead of running Keycloak."""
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

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        to_thread.current_default_thread_limiter().total_tokens = settings.threadpool_size
        yield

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
