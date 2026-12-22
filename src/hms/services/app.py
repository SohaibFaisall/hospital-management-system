"""The factory behind every service's `create_app`.

A service differs from the monolith in its routers and its event bus: the only subscriber
is the outbox, so every event leaves through the broker, whatever `settings.audit_mode`
says (that setting belongs to the monolith). A service that asks about another service's
records does so over HTTP.
"""

from collections.abc import Sequence

from fastapi import APIRouter, FastAPI

from hms.config import Settings
from hms.services.http_directory import HttpDirectory
from hms.shared.application import create_application, create_database, create_relay
from hms.shared.auth import TokenVerifier, request_token
from hms.shared.events import EventBus
from hms.shared.outbox import OutboxWriter


def create_service_app(
    name: str,
    routers: list[APIRouter],
    settings: Settings,
    token_verifier: TokenVerifier | None = None,
    extra_routers: Sequence[APIRouter] = (),
    *,
    run_relay: bool = True,
    uses_directory: bool = False,
) -> FastAPI:
    """`name` prefixes the routing keys of the service's events. Tests turn `run_relay` off."""
    database = create_database(settings)
    bus = EventBus()
    bus.subscribe_all(OutboxWriter(name))
    directory = None
    if uses_directory:
        directory = HttpDirectory(
            settings.patients_url,
            settings.scheduling_url,
            settings.internal_timeout_seconds,
            request_token.get,
            max_connections=settings.threadpool_size,  # one per thread that may be calling
        )
    return create_application(
        settings=settings,
        database=database,
        bus=bus,
        relay=create_relay(database, settings) if run_relay else None,
        token_verifier=token_verifier,
        directory=directory,
        on_shutdown=directory.close if directory else None,
        routers=[*routers, *extra_routers],
        title=f"Hospital Management System: {name} service",
        description=f"The {name} service of an architecture study. Synthetic data only.",
    )
