"""The factory behind every service's `create_app`.

A service differs from the monolith in its routers and its event bus: the only subscriber
is the outbox, so every event leaves through the broker, whatever `settings.audit_mode`
says (that setting belongs to the monolith). A service that asks about another service's
records does so over HTTP.
"""

from collections.abc import Sequence

from fastapi import APIRouter, FastAPI
from sqlalchemy import make_url

from hms.config import Settings
from hms.services.http_directory import HttpDirectory
from hms.shared.application import create_application, create_database, create_relay
from hms.shared.auth import TokenVerifier, request_token
from hms.shared.db import Base
from hms.shared.events import EventBus
from hms.shared.outbox import OutboxMessage, OutboxWriter

SERVICES = ("patients", "scheduling", "admissions", "billing", "audit")


def service_tables(name: str) -> set[str]:
    """The tables of a service's database: those of its module's models, and the outbox.

    Read from the mapped classes, so the module's models must have been imported: importing
    `hms.db_models` imports them all.
    """
    if name not in SERVICES:
        raise ValueError(f"Unknown service {name!r}. Valid names: {', '.join(SERVICES)}")
    models = f"hms.modules.{name}.models"
    owned = {m.local_table.name for m in Base.registry.mappers if m.class_.__module__ == models}
    if not owned:
        raise RuntimeError(f"No model of {models} is mapped: import it first")
    return owned | {OutboxMessage.__tablename__}


def require_own_database(url: str, service: str) -> None:
    """Refuse a database whose name is not this service's, such as the monolith's `hms`,
    which `.env.example` points HMS_DATABASE_URL at. For the tools that write to a
    service's database: its migrations and the importer. The message names no password."""
    parsed = make_url(url)
    # libpq lets a `dbname` query parameter override the name in the path.
    database = parsed.query.get("dbname", parsed.database) or ""
    if not database.endswith(f"_{service}"):
        raise ValueError(
            f"Refusing to write to database {database!r} for the {service} service: "
            f"its name must end in _{service}"
        )


def create_service_bus(name: str) -> EventBus:
    """The bus of a service, shared by its API and batch tools: the outbox is its only
    subscriber."""
    bus = EventBus()
    bus.subscribe_all(OutboxWriter(name))
    return bus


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
    bus = create_service_bus(name)
    directory = None
    if uses_directory:
        directory = HttpDirectory(
            settings.patients_url,
            settings.scheduling_url,
            settings.admissions_url,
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
