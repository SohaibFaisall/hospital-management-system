"""Upgrading an audit log that Phase 1 filled (migration d4a9e6b15c83), on PostgreSQL."""

import hashlib
import json
from collections.abc import Iterator
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.exc import ProgrammingError

from hms.modules.audit import service as audit
from hms.modules.patients.events import PatientRegistered
from hms.shared.db import Database
from tests.conftest import PROJECT_ROOT, TEST_DATABASE_URL
from tests.test_service_migrations import execute

BEFORE, AFTER = "c3d8f1a47b52", "d4a9e6b15c83"
# A scratch schema of hms_test, so the tables the other tests use stay at the newest revision.
SCHEMA = "audit_upgrade"
PHASE_1_COLUMNS = (
    "id, event_id, event_name, actor, subject_id, occurred_at, payload, prev_hash, hash"
)


@pytest.fixture
def config() -> Iterator[Config]:
    """Alembic on an empty schema, upgraded to the revision before `recorded_at`."""
    if not TEST_DATABASE_URL:
        pytest.skip("set HMS_TEST_DATABASE_URL to run the audit migration test")
    execute(TEST_DATABASE_URL, f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    execute(TEST_DATABASE_URL, f"CREATE SCHEMA {SCHEMA}")
    url = (
        make_url(TEST_DATABASE_URL)
        .update_query_dict({"options": f"-csearch_path={SCHEMA}"})
        .render_as_string(hide_password=False)
    )
    try:
        config = Config(str(PROJECT_ROOT / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
        command.upgrade(config, BEFORE)
        yield config
    finally:
        execute(TEST_DATABASE_URL, f"DROP SCHEMA {SCHEMA} CASCADE")


def phase_1_rows() -> list[dict]:
    """Three chained entries. The hash is spelled out here as Phase 1 computed it, so that a
    later change to `compute_hash` cannot hide that old entries no longer verify."""
    rows, previous = [], "0" * 64
    for number, (name, subject) in enumerate(
        [("PatientRegistered", "p1"), ("PatientRecordViewed", "p1"), ("PractitionerAdded", None)],
        start=1,
    ):
        row = {
            "event_id": f"event-{number}",
            "event_name": name,
            "actor": "dr.test",
            "subject_id": subject,
            "occurred_at": datetime(2026, 12, 20, 9, number, 0, 123456 * number),
            "payload": json.dumps({"number": number}),
            "prev_hash": previous,
        }
        content = [previous, *(row[k] for k in ("event_id", "event_name", "actor", "subject_id"))]
        content += [row["occurred_at"].isoformat(), row["payload"]]
        canonical = json.dumps(content, separators=(",", ":"))
        row["hash"] = previous = hashlib.sha256(canonical.encode()).hexdigest()
        rows.append(row)
    return rows


def test_a_phase_1_audit_log_survives_the_upgrade(config):
    database = Database(config.get_main_option("sqlalchemy.url"))
    select_phase_1 = text(f"SELECT {PHASE_1_COLUMNS} FROM audit_log ORDER BY id")
    insert = text(
        "INSERT INTO audit_log (event_id, event_name, actor, subject_id, occurred_at, payload,"
        " prev_hash, hash) VALUES (:event_id, :event_name, :actor, :subject_id, :occurred_at,"
        " :payload, :prev_hash, :hash)"
    )
    try:
        with database.engine.begin() as connection:
            connection.execute(insert, phase_1_rows())
            before = connection.execute(select_phase_1).all()
        assert len(before) == 3

        command.upgrade(config, AFTER)

        with database.engine.connect() as connection:
            assert connection.execute(select_phase_1).all() == before
            times = connection.execute(text("SELECT recorded_at, occurred_at FROM audit_log")).all()
        # Phase 1 chained an entry in the request that caused it: a lag of zero.
        assert all(recorded == occurred for recorded, occurred in times)

        command.upgrade(config, "head")  # today's code needs today's schema
        with database.session_factory.begin() as session:
            assert audit.verify_chain(session) == audit.ChainVerification(True, 3)
            audit.record_event(PatientRegistered(patient_id="p2", mrn="MRN-2"), session)
        with database.session_factory() as session:
            assert audit.verify_chain(session) == audit.ChainVerification(True, 4)
            newest = audit.list_entries(session, None, 1)[0]
        assert newest.prev_hash == before[-1].hash
        assert newest.recorded_at is not None

        # The migration switched the append-only trigger off for its backfill: it is on again.
        with (
            pytest.raises(ProgrammingError, match="append-only"),
            database.engine.begin() as connection,
        ):
            connection.execute(text("UPDATE audit_log SET actor = 'mallory'"))
    finally:
        database.engine.dispose()
