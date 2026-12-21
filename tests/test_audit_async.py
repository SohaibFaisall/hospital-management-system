"""M-async: the audit entry is written in the background, through the outbox.

These tests run in async mode whatever the suite's mode. There is no relay or worker
in-process; `drain_outbox_into_audit` does their job (see conftest).
"""

import threading
import time

import pika
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from hms.config import Settings
from hms.main import create_app
from hms.modules.audit.models import AuditEntry
from hms.shared import topology
from hms.shared.outbox import OutboxMessage
from hms.worker import build_audit_consumer
from tests.conftest import (
    DEFAULT_HEADERS,
    LocalKeyVerifier,
    drain_outbox_into_audit,
    register_patient,
    reset_database,
)
from tests.test_billing import account_for, admit, make_ward


def count(client, model) -> int:
    with client.app.state.db.session_factory() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_async_mode_commits_the_action_without_an_audit_entry(async_client):
    register_patient(async_client)

    assert count(async_client, AuditEntry) == 0
    assert count(async_client, OutboxMessage) == 1


def test_draining_chains_it_and_the_chain_verifies(async_client):
    patient = register_patient(async_client)

    assert drain_outbox_into_audit(async_client.app) == 1

    assert async_client.get("/audit/verify").json() == {
        "valid": True,
        "entries_checked": 1,
        "first_invalid_entry_id": None,
    }
    with async_client.app.state.db.session_factory() as session:
        entry = session.scalars(select(AuditEntry)).one()
    assert entry.subject_id == patient["id"]
    assert entry.recorded_at >= entry.occurred_at


def test_async_mode_admission_still_bills_synchronously(async_client):
    admission = admit(async_client, make_ward(async_client))
    async_client.post(f"/admissions/{admission['id']}/discharge", json={"disposition": "home"})

    account = account_for(async_client, admission)  # before any drain

    assert account["status"] == "invoiced"
    assert count(async_client, AuditEntry) == 0


def test_a_redelivered_event_is_recorded_once(async_client):
    register_patient(async_client)
    drain_outbox_into_audit(async_client.app)
    with async_client.app.state.db.session_factory.begin() as session:
        session.execute(OutboxMessage.__table__.update().values(sent_at=None))  # relay re-sends

    assert drain_outbox_into_audit(async_client.app) == 1  # handled again...

    assert count(async_client, AuditEntry) == 1  # ...but chained once


# --- The whole path: request -> outbox -> relay -> RabbitMQ -> worker -> audit_log ---


def test_the_entry_arrives_through_the_relay_and_the_worker(postgres_url, rabbitmq_url):
    """Needs PostgreSQL (HMS_TEST_DATABASE_URL) and RabbitMQ (HMS_TEST_RABBITMQ_URL)."""
    if not postgres_url:
        pytest.skip("the relay and the worker need PostgreSQL's row locks")
    settings = Settings(database_url=postgres_url, rabbitmq_url=rabbitmq_url, audit_mode="async")
    app = create_app(settings, LocalKeyVerifier())  # starts the relay with the app
    reset_database(app)
    purge_queues(rabbitmq_url)
    consumer = build_audit_consumer(settings)
    worker_thread = threading.Thread(target=consumer.run_forever, daemon=True)
    try:
        with TestClient(app, headers=DEFAULT_HEADERS) as client:
            worker_thread.start()
            patient = register_patient(client)

            deadline = time.monotonic() + 10
            trail = []
            while not trail and time.monotonic() < deadline:
                trail = client.get("/audit", params={"subject_id": patient["id"]}).json()
                time.sleep(0.05)

            assert [e["event_name"] for e in trail] == ["PatientRegistered"]
            assert client.get("/audit/verify").json()["valid"] is True
    finally:
        consumer.stop()
        worker_thread.join(timeout=10)
        consumer.database.engine.dispose()
        app.state.db.engine.dispose()


def purge_queues(rabbitmq_url: str) -> None:
    connection = pika.BlockingConnection(pika.URLParameters(rabbitmq_url))
    channel = connection.channel()
    topology.declare(channel)
    for queue in topology.QUEUES:
        channel.queue_purge(queue.name)
        channel.queue_purge(queue.dead_name)
    channel.queue_purge(topology.UNROUTED_QUEUE)
    connection.close()
