"""The FastAPI wiring shared by the monolith (`hms.main`) and the services (`hms.services`).

The callers choose the routers, the event bus and whether a relay runs; the database,
error handlers, `/health`, lifespan and app state are the same for both.
"""

from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager

from anyio import to_thread
from fastapi import APIRouter, FastAPI

from hms.config import Settings
from hms.shared.auth import JwksTokenVerifier, TokenVerifier
from hms.shared.db import Database
from hms.shared.directory import Directory
from hms.shared.errors import register_error_handlers
from hms.shared.events import EventBus
from hms.shared.relay import Relay


def create_database(settings: Settings) -> Database:
    """The pooled database. With `auto_create_schema` it also creates the tables of every
    model imported so far, so call it after the modules are imported."""
    database = Database(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout_seconds=settings.db_pool_timeout_seconds,
    )
    if settings.auto_create_schema:
        # In-memory test databases only. Real databases are managed by Alembic migrations.
        database.create_schema()
    return database


def create_relay(database: Database, settings: Settings) -> Relay:
    return Relay(database, settings.rabbitmq_url, poll_interval_ms=settings.outbox_poll_interval_ms)


def create_application(
    *,
    settings: Settings,
    database: Database,
    bus: EventBus,
    relay: Relay | None,
    token_verifier: TokenVerifier | None,
    routers: Iterable[APIRouter],
    title: str,
    description: str,
    directory: Directory | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> FastAPI:
    """`relay`, if given, runs for as long as the app serves; `on_shutdown` runs after it.
    `directory` is needed by the Admissions and Scheduling routes."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        to_thread.current_default_thread_limiter().total_tokens = settings.threadpool_size
        if relay is not None:
            relay.start()
        try:
            yield
        finally:
            try:
                if relay is not None:
                    await to_thread.run_sync(relay.stop)  # may wait for a publish in flight
            finally:
                if on_shutdown is not None:
                    on_shutdown()

    app = FastAPI(
        lifespan=lifespan,
        title=title,
        version="0.1.0",
        description=(
            f"{description}\n\nClick **Authorize** and sign in with a demo user (see the README)."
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
    app.state.directory = directory
    app.state.token_verifier = token_verifier or JwksTokenVerifier.from_settings(settings)

    register_error_handlers(app)
    for router in routers:
        app.include_router(router)

    @app.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
