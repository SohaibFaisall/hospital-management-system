"""The factory behind every service's `create_app`.

A service differs from the monolith in its routers and its event bus: the only subscriber
is the outbox, so every event leaves through the broker, whatever `settings.audit_mode`
says (that setting belongs to the monolith).
"""

from collections.abc import Sequence

from fastapi import APIRouter, FastAPI

from hms.config import Settings
from hms.shared.application import create_application, create_database, create_relay
from hms.shared.auth import TokenVerifier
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
) -> FastAPI:
    """`name` prefixes the routing keys of the service's events. Tests turn `run_relay` off."""
    database = create_database(settings)
    bus = EventBus()
    bus.subscribe_all(OutboxWriter(name))
    return create_application(
        settings=settings,
        database=database,
        bus=bus,
        relay=create_relay(database, settings) if run_relay else None,
        token_verifier=token_verifier,
        routers=[*routers, *extra_routers],
        title=f"Hospital Management System: {name} service",
        description=f"The {name} service of an architecture study. Synthetic data only.",
    )
