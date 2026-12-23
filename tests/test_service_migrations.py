"""The baseline migration of each service (`migrations_services/`), on PostgreSQL.

Each service is migrated into its own `hms_test_<service>` database, as its own role, so a
missing privilege shows up. The monolith's migrations are the reference: what they leave in
place for a module's tables must be in that service's database too.
"""

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from alembic import command, util
from alembic.config import Config
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.exc import OperationalError, ProgrammingError

import hms.db_models  # noqa: F401  (registers every model)
from hms.config import Settings
from hms.services.app import SERVICES, service_tables
from hms.shared.db import Base
from tests.conftest import PROJECT_ROOT, TEST_DATABASE_URL

# Spelled out here, so a table that moves between modules is noticed.
TABLES = {
    "patients": {"patients"},
    "scheduling": {"practitioners", "appointments"},
    "admissions": {"wards", "beds", "admissions", "bed_assignments"},
    "billing": {
        "tariffs",
        "billing_accounts",
        "billing_stay_segments",
        "billing_charge_lines",
        "billing_payments",
        "billing_processed_events",
    },
    "audit": {"audit_log"},
}
# Filled in by the migration with the time it ran, so it differs between two migrations.
MIGRATION_TIME_COLUMNS = {"updated_at"}
# A scratch schema of hms_test, so comparing doesn't depend on what the other tests left there.
MONOLITH_SCHEMA = "monolith_reference"


def alembic_config(*x: str, url: str | None = None) -> Config:
    """As `alembic -c alembic_services.ini -x ...` builds it."""
    config = Config(
        str(PROJECT_ROOT / "alembic_services.ini"), cmd_opts=argparse.Namespace(x=list(x))
    )
    if url:
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def service_config(name: str, url: str | None = None) -> Config:
    return alembic_config(f"service={name}", url=url)


@contextmanager
def connect(url: str, **options: Any) -> Iterator[Any]:
    engine = create_engine(url, **options)
    try:
        with engine.connect() as connection:
            yield connection
    finally:
        engine.dispose()


def rows(url: str, query: str, **parameters: Any) -> list[tuple]:
    with connect(url) as connection:
        return [tuple(row) for row in connection.execute(text(query), parameters)]


def execute(url: str, statement: str) -> None:
    with connect(url, isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text(statement))


def url_for(**changes: str) -> str:
    return make_url(TEST_DATABASE_URL).set(**changes).render_as_string(hide_password=False)


@pytest.fixture(scope="module")
def service_urls() -> Iterator[dict[str, str]]:
    """A migrated `hms_test_<service>` database per service, dropped afterwards."""
    if not TEST_DATABASE_URL:
        pytest.skip("set HMS_TEST_DATABASE_URL to run the service migration tests")
    admin = url_for(database="postgres")
    urls = {}
    try:
        for name in SERVICES:
            role, database = f"hms_{name}", f"hms_test_{name}"
            # The password convention of docker/postgres/init/02-databases.sql. A role that
            # exists is left as it is.
            if not rows(admin, "SELECT 1 FROM pg_roles WHERE rolname = :role", role=role):
                execute(admin, f"CREATE ROLE {role} LOGIN PASSWORD '{role}_local_dev'")
            execute(admin, f"DROP DATABASE IF EXISTS {database} WITH (FORCE)")
            execute(admin, f"CREATE DATABASE {database} OWNER {role}")
            execute(admin, f"REVOKE CONNECT ON DATABASE {database} FROM PUBLIC")
            urls[name] = url_for(username=role, password=f"{role}_local_dev", database=database)
            command.upgrade(service_config(name, urls[name]), "head")
        yield urls
    finally:
        for name in SERVICES:
            execute(admin, f"DROP DATABASE IF EXISTS hms_test_{name} WITH (FORCE)")


@pytest.fixture(scope="module")
def monolith_url() -> Iterator[str]:
    """The monolith's history, freshly migrated into its own schema of hms_test."""
    if not TEST_DATABASE_URL:
        pytest.skip("set HMS_TEST_DATABASE_URL to run the service migration tests")
    execute(TEST_DATABASE_URL, f"DROP SCHEMA IF EXISTS {MONOLITH_SCHEMA} CASCADE")
    execute(TEST_DATABASE_URL, f"CREATE SCHEMA {MONOLITH_SCHEMA}")
    url = (
        make_url(TEST_DATABASE_URL)
        .update_query_dict({"options": f"-csearch_path={MONOLITH_SCHEMA}"})
        .render_as_string(hide_password=False)
    )
    try:
        config = Config(str(PROJECT_ROOT / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
        command.upgrade(config, "head")
        yield url
    finally:
        execute(TEST_DATABASE_URL, f"DROP SCHEMA {MONOLITH_SCHEMA} CASCADE")


def table_names(url: str) -> set[str]:
    query = "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
    return {name for (name,) in rows(url, query)}


# Everything a migration can leave behind, each row starting with the table it belongs to.
CATALOG = {
    "columns": """
        SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
               pg_get_expr(d.adbin, d.adrelid), a.attidentity::text, a.attcollation::regcollation
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid AND c.relkind = 'r'
        LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
        WHERE c.relnamespace = current_schema()::regnamespace
          AND a.attnum > 0 AND NOT a.attisdropped
        ORDER BY c.relname, a.attnum
    """,
    "constraints": """
        SELECT c.relname, o.conname, o.contype::text, pg_get_constraintdef(o.oid), o.convalidated
        FROM pg_constraint o JOIN pg_class c ON c.oid = o.conrelid
        WHERE c.relnamespace = current_schema()::regnamespace
        ORDER BY c.relname, o.conname
    """,
    "indexes": """
        SELECT tablename, indexname, indexdef FROM pg_indexes
        WHERE schemaname = current_schema() ORDER BY tablename, indexname
    """,
    "triggers": """
        SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid), t.tgenabled::text
        FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
        WHERE c.relnamespace = current_schema()::regnamespace AND NOT t.tgisinternal
        ORDER BY c.relname, t.tgname
    """,
    "functions": """
        SELECT c.relname, pg_get_functiondef(p.oid)
        FROM pg_proc p
        LEFT JOIN pg_trigger t ON t.tgfoid = p.oid
        LEFT JOIN pg_class c ON c.oid = t.tgrelid
        WHERE p.pronamespace = current_schema()::regnamespace
        ORDER BY p.proname, c.relname
    """,
    "sequences": """
        SELECT t.relname, s.sequencename, s.data_type::text, s.start_value, s.increment_by,
               s.min_value, s.max_value, s.cycle
        FROM pg_sequences s
        LEFT JOIN pg_depend d
               ON d.objid = format('%I.%I', s.schemaname, s.sequencename)::regclass
              AND d.deptype = 'a'
        LEFT JOIN pg_class t ON t.oid = d.refobjid
        WHERE s.schemaname = current_schema() ORDER BY s.sequencename
    """,
}


def schema_of(url: str) -> dict[str, list[tuple]]:
    """The catalog of the current schema, with the schema's own name taken out of it."""
    ((schema,),) = rows(url, "SELECT current_schema()")
    return {
        kind: [
            tuple(v.replace(f"{schema}.", "") if isinstance(v, str) else v for v in row)
            for row in rows(url, query)
        ]
        for kind, query in CATALOG.items()
    }


def seed_rows(url: str, table: str) -> list[list[tuple[str, Any]]]:
    with connect(url) as connection:
        found = connection.execute(text(f"SELECT * FROM {table}")).mappings().all()
    return sorted(
        ([(k, v) for k, v in row.items() if k not in MIGRATION_TIME_COLUMNS] for row in found),
        key=repr,
    )


# --- What needs no database ---------------------------------------------------------


@pytest.mark.parametrize("name", SERVICES)
def test_service_tables_are_the_modules_models_and_the_outbox(name):
    assert service_tables(name) == TABLES[name] | {"outbox"}


def test_every_table_belongs_to_a_service():
    assert set().union(*(service_tables(name) for name in SERVICES)) == set(Base.metadata.tables)


def test_service_tables_refuses_an_unknown_service():
    with pytest.raises(ValueError, match="patients, scheduling, admissions, billing, audit"):
        service_tables("pharmacy")


@pytest.mark.parametrize("x", [[], ["service="], ["service=pharmacy"], ["billing"]])
def test_a_missing_or_unknown_service_is_refused(x):
    config = alembic_config(*x, url="postgresql+psycopg://nobody@127.0.0.1:1/nothing")

    with pytest.raises(util.CommandError) as refused:
        command.upgrade(config, "head")

    assert "-x service=<name>" in str(refused.value)
    assert "patients, scheduling, admissions, billing, audit" in str(refused.value)


def test_a_service_is_not_migrated_into_the_default_database(monkeypatch, tmp_path):
    """Without a URL the settings would fall back to the monolith's `hms` database."""
    monkeypatch.delenv("HMS_DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)  # no .env here

    class UnreachableDefault(Settings):
        # Should the guard regress, this test must not be able to reach the real `hms`.
        database_url: str = "postgresql+psycopg://nobody@127.0.0.1:1/nothing"

    monkeypatch.setattr("hms.config.Settings", UnreachableDefault)

    with pytest.raises(util.CommandError, match="Set HMS_DATABASE_URL"):
        command.upgrade(service_config("billing"), "head")


@pytest.mark.parametrize("source", ["environment", "option"])
@pytest.mark.parametrize(
    "target",
    ["hms", "hms_patients", "billing", "hms_billing_old", "hms_billing?dbname=hms"],
)
def test_a_service_is_not_migrated_into_a_database_that_is_not_its_own(
    monkeypatch, tmp_path, source, target
):
    """.env.example points HMS_DATABASE_URL at the monolith's `hms`: an easy mistake."""
    monkeypatch.chdir(tmp_path)  # no .env here
    # Port 1 answers nothing, so a regressed guard fails to connect and touches no data.
    url = f"postgresql+psycopg://hms:s3cret@127.0.0.1:1/{target}"
    if source == "environment":
        monkeypatch.setenv("HMS_DATABASE_URL", url)
        config = service_config("billing")
    else:
        monkeypatch.delenv("HMS_DATABASE_URL", raising=False)
        config = service_config("billing", url)

    with pytest.raises(util.CommandError) as refused:
        command.upgrade(config, "head")

    named = "hms" if "dbname=" in target else target
    assert f"'{named}'" in str(refused.value)
    assert "_billing" in str(refused.value)
    assert "s3cret" not in str(refused.value)


# --- Against PostgreSQL ---------------------------------------------------------------


@pytest.mark.parametrize("name", SERVICES)
def test_each_service_database_has_exactly_its_tables(service_urls, name):
    assert table_names(service_urls[name]) == service_tables(name) | {f"alembic_version_{name}"}


@pytest.mark.parametrize("name", SERVICES)
def test_service_schema_matches_models(service_urls, name):
    command.check(service_config(name, service_urls[name]))


def test_check_reports_a_table_the_service_should_not_have(service_urls):
    url = service_urls["patients"]
    execute(url, "CREATE TABLE stray (id integer)")
    try:
        with pytest.raises(util.AutogenerateDiffsDetected, match="stray"):
            command.check(service_config("patients", url))
    finally:
        execute(url, "DROP TABLE stray")


def test_the_url_comes_from_the_option_and_then_the_environment(service_urls, monkeypatch):
    url = service_urls["patients"]

    monkeypatch.setenv("HMS_DATABASE_URL", url_for(database="hms_test_nowhere"))
    command.check(service_config("patients", url))

    monkeypatch.setenv("HMS_DATABASE_URL", url)
    command.check(service_config("patients"))


@pytest.mark.parametrize("name", SERVICES)
def test_service_schema_matches_the_monoliths(service_urls, monolith_url, name):
    tables = service_tables(name)
    monolith, service = schema_of(monolith_url), schema_of(service_urls[name])
    version_table = f"alembic_version_{name}"

    for kind in CATALOG:
        expected = [row for row in monolith[kind] if row[0] in tables]
        actual = [row for row in service[kind] if row[0] != version_table]
        assert actual == expected, kind
    for table in tables:
        assert seed_rows(service_urls[name], table) == seed_rows(monolith_url, table), table


def test_old_admissions_code_can_write_to_the_migrated_database(service_urls):
    """During an update, the old process does not know the emergency column yet."""
    with connect(service_urls["admissions"]) as connection:  # closed without a commit
        connection.execute(
            text("INSERT INTO wards VALUES ('w', 'W', 'Ward', 'general', CURRENT_TIMESTAMP)")
        )
        connection.execute(
            text("INSERT INTO beds VALUES ('b', 'w', 'B1', 'occupied', CURRENT_TIMESTAMP)")
        )
        emergency = connection.scalar(
            text(
                "INSERT INTO admissions"
                " (id, patient_id, current_bed_id, status, reason, admitted_at)"
                " VALUES ('a', 'p', 'b', 'admitted', 'Synthetic', CURRENT_TIMESTAMP)"
                " RETURNING emergency"
            )
        )

    assert emergency is False


def test_the_services_cover_everything_in_the_monoliths_schema(monolith_url):
    monolith = schema_of(monolith_url)
    every_table = set().union(*(service_tables(name) for name in SERVICES))

    assert table_names(monolith_url) == every_table | {"alembic_version"}
    for kind, found in monolith.items():  # nothing that belongs to no table, e.g. a function
        assert {row[0] for row in found} <= every_table | {"alembic_version"}, kind
    # The comparison above has something to compare.
    assert monolith["triggers"] and monolith["functions"] and monolith["sequences"]
    assert seed_rows(monolith_url, "tariffs")


def test_the_monolith_has_no_foreign_key_between_modules(monolith_url):
    """If it had one, the baselines would have to leave it out."""
    owner = {table: name for name in SERVICES for table in TABLES[name]}
    foreign_keys = rows(
        monolith_url,
        "SELECT conrelid::regclass::text, confrelid::regclass::text FROM pg_constraint"
        " WHERE contype = 'f' AND connamespace = current_schema()::regnamespace",
    )

    assert foreign_keys
    assert [(a, b) for a, b in foreign_keys if owner[a] != owner[b]] == []


def test_audit_trigger_blocks_updates_in_hms_audit(service_urls):
    url = service_urls["audit"]
    execute(
        url,
        "INSERT INTO audit_log (event_id, event_name, actor, occurred_at, recorded_at, payload,"
        " prev_hash, hash) VALUES ('e1', 'Test', 'dr.test', now(), now(), '{}', '0', '1')",
    )

    for statement in ("UPDATE audit_log SET actor = 'mallory'", "DELETE FROM audit_log"):
        with pytest.raises(ProgrammingError, match="audit_log is append-only"):
            execute(url, statement)

    assert rows(url, "SELECT actor FROM audit_log") == [("dr.test",)]


def test_service_user_cannot_connect_to_another_service_database(service_urls):
    billing = make_url(service_urls["billing"])
    # The same user and password do open its own database...
    assert rows(service_urls["billing"], "SELECT current_user") == [("hms_billing",)]

    other = billing.set(database="hms_test_patients").render_as_string(hide_password=False)
    with pytest.raises(OperationalError, match="permission denied for database"):
        rows(other, "SELECT 1")


# Last: it rebuilds the databases the tests above look at.
@pytest.mark.parametrize("name", SERVICES)
def test_each_baseline_downgrades_and_upgrades_again(service_urls, name):
    url = service_urls[name]
    before = schema_of(url)

    command.downgrade(service_config(name, url), "base")
    emptied = schema_of(url)
    assert table_names(url) == {f"alembic_version_{name}"}
    assert emptied["functions"] == [] and emptied["sequences"] == []

    command.upgrade(service_config(name, url), "head")
    assert schema_of(url) == before
