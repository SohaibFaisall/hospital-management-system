"""Alembic environment of the services: `-x service=<name>` picks the service.

Each service has its own history in `<service>/versions`, its own version table and, in its
own database, only the tables of its module and the outbox.
"""

from pathlib import Path

from alembic import context, util
from sqlalchemy import MetaData, engine_from_config, make_url, pool

import hms.db_models  # noqa: F401  (registers every model on Base.metadata)
from hms.config import Settings
from hms.services.app import SERVICES, service_tables
from hms.shared.db import Base

config = context.config

service = context.get_x_argument(as_dictionary=True).get("service", "")
if service not in SERVICES:
    problem = f"unknown service {service!r}" if service else "no service given"
    raise util.CommandError(
        f"{problem}: pass -x service=<name>, where <name> is one of {', '.join(SERVICES)}"
    )

# Set before the first look at the revisions, which Alembic loads lazily.
context.script.version_locations = [Path(__file__).parent / service / "versions"]

# Only this service's tables, so autogenerate and `check` compare nothing else. A table in
# the database that is not among them is reported.
target_metadata = MetaData()
for table in service_tables(service):
    Base.metadata.tables[table].to_metadata(target_metadata)

options = {"version_table": f"alembic_version_{service}", "compare_type": True}

# A URL set programmatically (the test suite does this) wins over the environment.
if not config.get_main_option("sqlalchemy.url"):
    settings = Settings()
    # The default is the monolith's database, which no service may be migrated into.
    if "database_url" not in settings.model_fields_set:
        raise util.CommandError(f"Set HMS_DATABASE_URL to the {service} service's database")
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))


def require_own_database(url: str) -> None:
    """Refuse a database whose name is not this service's, such as the monolith's `hms`,
    which `.env.example` points HMS_DATABASE_URL at. The message names no password."""
    parsed = make_url(url)
    # libpq lets a `dbname` query parameter override the name in the path.
    database = parsed.query.get("dbname", parsed.database) or ""
    if not database.endswith(f"_{service}"):
        raise util.CommandError(
            f"Refusing to migrate the {service} service into database {database!r}: "
            f"its name must end in _{service}"
        )


require_own_database(config.get_main_option("sqlalchemy.url"))


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        **options,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, **options)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
