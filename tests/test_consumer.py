"""Consumers: one transaction per message, idempotent, retried, then dead-lettered.

`process` needs no broker, so those tests run on SQLite and PostgreSQL alike. The tests that
publish to RabbitMQ use the `rabbitmq_url` fixture (HMS_TEST_RABBITMQ_URL).
"""

import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from functools import partial
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pika
import psycopg
import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from hms.main import create_event_bus  # noqa: F401  (importing hms.main registers every event)
from hms.modules.admissions.events import PatientAdmitted
from hms.modules.audit import service as audit
from hms.modules.audit.models import AuditEntry
from hms.modules.billing.models import BillingAccount
from hms.modules.billing.service import BillingSaga, seed_default_tariffs
from hms.modules.patients.events import PatientRegistered
from hms.shared import event_codec, topology
from hms.shared.consumer import Consumer, StorageUnavailable
from hms.shared.db import Database
from hms.shared.errors import ServiceUnavailableError
from hms.shared.events import DomainEvent, EventBus

CLEARED = (
    "outbox, audit_log, billing_processed_events, billing_payments, billing_charge_lines,"
    " billing_stay_segments, billing_accounts, tariffs"
)


@pytest.fixture
def db(postgres_url: str | None) -> Iterator[Database]:
    """A bare Database with an empty schema and the default tariffs."""
    if postgres_url:
        database = Database(postgres_url)
        with database.engine.begin() as connection:
            connection.execute(text(f"TRUNCATE {CLEARED} RESTART IDENTITY CASCADE"))
    else:
        database = Database("sqlite://")
        database.create_schema()
    with database.session_factory.begin() as session:
        seed_default_tariffs(session)
    yield database
    database.engine.dispose()


def registered(patient_id: str = "p1") -> PatientRegistered:
    return PatientRegistered(patient_id=patient_id, mrn=f"MRN-{patient_id}")


def admitted(admission_id: str = "adm-1") -> PatientAdmitted:
    return PatientAdmitted(
        occurred_at=datetime(2026, 3, 4, 10, 10, tzinfo=UTC),
        admission_id=admission_id,
        patient_id="p1",
        ward_id="w",
        ward_type="general",
        bed_id="b1",
        attending_practitioner_id=None,
    )


def count(database: Database, model) -> int:
    with database.session_factory() as session:
        return session.scalar(select(func.count()).select_from(model))


def consumer_for(database: Database, handler, **options) -> Consumer:
    return Consumer(
        database,
        "amqp://unused/",
        queue=topology.AUDIT_QUEUE,
        handler=handler,
        retry_pause=0.01,
        **options,
    )


# --- Idempotency (no broker) ---------------------------------------------------


def test_same_event_twice_gives_one_audit_entry(db):
    consumer = consumer_for(db, audit.record_event)
    body = event_codec.encode(registered())

    assert consumer.process(body) is True
    assert consumer.process(body) is True

    assert count(db, AuditEntry) == 1


def test_same_admission_twice_gives_one_billing_account(db):
    bus = EventBus()
    BillingSaga(bus, "GBP", ZoneInfo("UTC")).register()
    consumer = consumer_for(db, bus.deliver)
    body = event_codec.encode(admitted())

    assert consumer.process(body) is True
    assert consumer.process(body) is True

    assert count(db, BillingAccount) == 1


def test_a_consumer_does_not_run_the_publisher_side_catch_alls(db):
    bus = EventBus()
    seen: list[DomainEvent] = []
    bus.subscribe_all(lambda event, session: seen.append(event))
    consumer = consumer_for(db, bus.deliver)

    assert consumer.process(event_codec.encode(registered())) is True

    assert seen == []


# --- Retries, transactions and poison messages (no broker) ---------------------


class Flaky:
    """Fails `failures` times, then writes an audit entry."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def __call__(self, event: DomainEvent, session) -> None:
        self.calls += 1
        audit.record_event(event, session)  # written, then rolled back if we raise below
        if self.calls <= self.failures:
            raise RuntimeError("transient")


def test_a_handler_failing_twice_then_succeeding_is_processed(db):
    handler = Flaky(failures=2)
    consumer = consumer_for(db, handler)

    assert consumer.process(event_codec.encode(registered())) is True

    assert handler.calls == 3
    assert count(db, AuditEntry) == 1  # the two failed attempts left nothing behind


def test_a_handler_always_failing_is_dead_lettered_after_three_attempts(db, caplog):
    handler = Flaky(failures=99)
    consumer = consumer_for(db, handler)
    event = registered()

    with caplog.at_level("ERROR", logger="hms.shared.consumer"):
        assert consumer.process(event_codec.encode(event)) is False

    assert handler.calls == 3
    assert count(db, AuditEntry) == 0  # every attempt rolled back
    assert "audit.all" in caplog.text and event.event_id in caplog.text


def test_the_number_of_attempts_is_configurable(db):
    handler = Flaky(failures=99)
    consumer = consumer_for(db, handler, attempts=5)

    assert consumer.process(event_codec.encode(registered())) is False

    assert handler.calls == 5


class DatabaseDown:
    """Fails with a connection error `failures` times, after writing, then succeeds."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def __call__(self, event: DomainEvent, session) -> None:
        self.calls += 1
        audit.record_event(event, session)
        if self.calls <= self.failures:
            raise OperationalError("SELECT 1", {}, ConnectionError("database is down"))


def test_a_database_outage_asks_for_a_requeue_and_never_dead_letters(db):
    handler = DatabaseDown(failures=99)
    consumer = consumer_for(db, handler)

    with pytest.raises(StorageUnavailable):
        consumer.process(event_codec.encode(registered()))

    assert handler.calls == 1  # an outage does not use up the attempts
    assert count(db, AuditEntry) == 0


@pytest.mark.parametrize(
    "body",
    [
        b'{"event_id":"e","occurred_at":"2026-03-04T10:00:00+00:00","actor":"x",'
        b'"name":"NoSuchEvent","payload":{}}',  # UnknownEventError
        b"not json at all",  # JSONDecodeError
        b'{"name":"PatientRegistered"}',  # KeyError: no payload
        b'{"event_id":"e","occurred_at":"2026-03-04T10:00:00+00:00","actor":"x",'
        b'"name":"PatientRegistered","payload":{"nope":1}}',  # KeyError / TypeError
        b'{"event_id":"e","occurred_at":"yesterday","actor":"x",'
        b'"name":"PatientRegistered","payload":{"patient_id":"p","mrn":"m"}}',  # ValueError
        b"[1, 2]",  # TypeError: a list is not an event
        b"\xff\xfe",  # not even text
    ],
)
def test_any_undecodable_body_is_dead_lettered_without_retrying(db, body, caplog):
    handler = Flaky(failures=0)
    consumer = consumer_for(db, handler)

    with caplog.at_level("ERROR", logger="hms.shared.consumer"):
        assert consumer.process(body) is False

    assert handler.calls == 0
    assert "audit.all" in caplog.text


# --- With a broker --------------------------------------------------------------


@pytest.fixture
def clean_topology(rabbitmq_url: str):
    """Declares the real topology and empties its queues before and after the test."""
    connection = pika.BlockingConnection(pika.URLParameters(rabbitmq_url))
    channel = connection.channel()

    def purge() -> None:
        topology.declare(channel)
        names = [topology.UNROUTED_QUEUE]
        for definition in topology.QUEUES:
            names += [definition.name, definition.dead_name]
        for name in names:
            channel.queue_purge(name)

    purge()
    yield channel
    purge()
    connection.close()


def publish(channel, routing_key: str, body: bytes, message_id: str) -> None:
    channel.basic_publish(
        topology.EXCHANGE,
        routing_key,
        body,
        pika.BasicProperties(delivery_mode=2, message_id=message_id),
    )


def wait_for(condition, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def depth(channel, name: str) -> int:
    return channel.queue_declare(name, passive=True).method.message_count


def test_a_second_billing_worker_gets_nothing_while_the_first_one_lives(
    rabbitmq_url, clean_topology
):
    """Billing needs a patient's events in order, so the queue has one active consumer."""
    second = pika.BlockingConnection(pika.URLParameters(rabbitmq_url))
    received: list[list[bytes]] = [[], []]
    try:
        channels = [clean_topology, second.channel()]
        for channel, bodies in zip(channels, received, strict=True):
            channel.basic_consume(
                topology.BILLING_QUEUE.name,
                lambda *args, bodies=bodies: bodies.append(args[-1]),
                auto_ack=True,
            )
        for number in range(6):
            publish(clean_topology, "admissions.PatientAdmitted", b"%d" % number, str(number))

        def pump() -> bool:
            for channel in channels:
                channel.connection.process_data_events(0.05)
            return len(received[0]) + len(received[1]) == 6

        assert wait_for(pump)
        assert received == [[b"0", b"1", b"2", b"3", b"4", b"5"], []]
    finally:
        second.close()


def test_a_dead_letter_goes_to_its_own_queue_only(clean_topology):
    """audit.all is bound to `#`, so its dead queue must not collect billing's rejects."""
    channel = clean_topology
    publish(channel, "admissions.PatientAdmitted", b"{}", "m1")
    method, _, _ = channel.basic_get(topology.BILLING_QUEUE.name)
    assert method is not None
    channel.basic_nack(method.delivery_tag, requeue=False)

    assert wait_for(lambda: depth(channel, topology.BILLING_QUEUE.dead_name) == 1)
    assert depth(channel, topology.AUDIT_QUEUE.dead_name) == 0


def run_in_background(consumer: Consumer) -> threading.Thread:
    thread = threading.Thread(target=consumer.run_forever, daemon=True)
    thread.start()
    return thread


def test_unknown_event_is_dead_lettered_and_the_queue_continues(db, rabbitmq_url, clean_topology):
    channel = clean_topology
    valid = registered("p9")
    unknown = (
        b'{"event_id":"u1","occurred_at":"2026-03-04T10:00:00+00:00","actor":"x",'
        b'"name":"NoSuchEvent","payload":{}}'
    )
    publish(channel, "patients.NoSuchEvent", unknown, "u1")
    publish(channel, "patients.PatientRegistered", event_codec.encode(valid), valid.event_id)

    consumer = Consumer(db, rabbitmq_url, queue=topology.AUDIT_QUEUE, handler=audit.record_event)
    thread = run_in_background(consumer)
    try:
        assert wait_for(lambda: count(db, AuditEntry) == 1)
        assert wait_for(lambda: depth(channel, topology.AUDIT_QUEUE.dead_name) == 1)
    finally:
        consumer.stop()
        thread.join(timeout=10)

    method, _, body = channel.basic_get(topology.AUDIT_QUEUE.dead_name, auto_ack=True)
    assert body == unknown
    with db.session_factory() as session:
        assert session.scalar(select(AuditEntry.event_id)) == valid.event_id
    assert depth(channel, topology.AUDIT_QUEUE.name) == 0  # both were settled
    assert not thread.is_alive()


def test_a_failing_handler_is_retried_and_then_dead_lettered_through_the_broker(
    db, rabbitmq_url, clean_topology
):
    channel = clean_topology
    handler = Flaky(failures=99)
    event = registered("p8")
    publish(channel, "patients.PatientRegistered", event_codec.encode(event), event.event_id)

    consumer = Consumer(
        db, rabbitmq_url, queue=topology.AUDIT_QUEUE, handler=handler, retry_pause=0.01
    )
    thread = run_in_background(consumer)
    try:
        assert wait_for(lambda: depth(channel, topology.AUDIT_QUEUE.dead_name) == 1)
    finally:
        consumer.stop()
        thread.join(timeout=10)

    assert handler.calls == 3
    assert count(db, AuditEntry) == 0


def test_a_message_hit_by_a_database_outage_is_redelivered_and_processed_once(
    db, rabbitmq_url, clean_topology
):
    channel = clean_topology
    handler = DatabaseDown(failures=2)
    event = registered("p6")
    publish(channel, "patients.PatientRegistered", event_codec.encode(event), event.event_id)

    consumer = Consumer(
        db, rabbitmq_url, queue=topology.AUDIT_QUEUE, handler=handler, retry_pause=0.01
    )
    thread = run_in_background(consumer)
    try:
        assert wait_for(lambda: count(db, AuditEntry) == 1)
    finally:
        consumer.stop()
        thread.join(timeout=10)

    assert handler.calls == 3  # two outages, then success
    assert count(db, AuditEntry) == 1
    assert depth(channel, topology.AUDIT_QUEUE.dead_name) == 0
    assert depth(channel, topology.AUDIT_QUEUE.name) == 0


def test_a_message_is_acknowledged_only_after_its_transaction_commits(
    db, rabbitmq_url, clean_topology, monkeypatch
):
    steps: list[str] = []
    event_listener = sa_event.listens_for(db.engine, "commit")
    event_listener(lambda connection: steps.append("commit"))
    original_ack = Consumer._ack
    monkeypatch.setattr(
        Consumer, "_ack", lambda self, *args: (steps.append("ack"), original_ack(self, *args))
    )
    event = registered("p7")
    publish(clean_topology, "patients.PatientRegistered", event_codec.encode(event), "p7")

    consumer = Consumer(db, rabbitmq_url, queue=topology.AUDIT_QUEUE, handler=audit.record_event)
    thread = run_in_background(consumer)
    try:
        assert wait_for(lambda: "ack" in steps)
    finally:
        consumer.stop()
        thread.join(timeout=10)

    assert steps.index("commit") < steps.index("ack")
    assert count(db, AuditEntry) == 1


# --- The loop survives (no broker needed) ----------------------------------------


def fake_broker(monkeypatch, deliveries):
    """Replaces pika.BlockingConnection with one whose channel yields `deliveries`
    (None means an idle poll). Returns the channel mock."""
    channel = MagicMock()
    channel.consume.return_value = iter(
        [
            (None, None, None) if d is None else (MagicMock(delivery_tag=1), None, d)
            for d in deliveries
        ]
    )
    connection = MagicMock()
    connection.channel.return_value = channel
    monkeypatch.setattr(pika, "BlockingConnection", lambda parameters: connection)
    return channel


def test_an_idle_poll_resets_the_back_off(db, monkeypatch):
    consumer = consumer_for(db, audit.record_event)
    fake_broker(monkeypatch, [None])
    consumer._failures = 6

    consumer._consume()

    assert consumer._failures == 0


def test_a_handled_message_resets_the_back_off(db, monkeypatch):
    consumer = consumer_for(db, audit.record_event)
    channel = fake_broker(monkeypatch, [event_codec.encode(registered())])
    consumer._failures = 6

    consumer._consume()

    channel.basic_ack.assert_called_once()
    assert consumer._failures == 0


def test_run_forever_survives_an_unexpected_exception(db, monkeypatch, caplog):
    consumer = consumer_for(db, audit.record_event)
    calls = []

    def consume() -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RecursionError("maximum recursion depth exceeded")
        consumer.stop()

    monkeypatch.setattr(consumer, "_consume", consume)
    thread = threading.Thread(target=consumer.run_forever, daemon=True)
    thread.start()
    thread.join(timeout=5)

    assert not thread.is_alive()
    assert len(calls) == 2  # it went round again
    assert "RecursionError" in caplog.text and "Traceback" in caplog.text


def test_a_pathologically_nested_body_is_dead_lettered_not_retried_forever(db):
    consumer = consumer_for(db, audit.record_event)
    body = b'{"a":' * 200_000 + b"1" + b"}" * 200_000

    assert consumer.process(body) is False


# --- Temporary failures are redelivered, never dead-lettered (no broker) -----------


def programming_error(driver_error: Exception) -> ProgrammingError:
    return ProgrammingError("SELECT 1", {}, driver_error)


@pytest.mark.parametrize(
    "failure",
    [
        ServiceUnavailableError("The audit log is busy"),
        programming_error(psycopg.errors.UndefinedTable('relation "audit_log" does not exist')),
        programming_error(psycopg.errors.UndefinedColumn("column recorded_at does not exist")),
        PoolTimeoutError("QueuePool limit of size 2 overflow 0 reached"),
    ],
    ids=["chain-lock-timeout", "undefined-table", "undefined-column", "pool-timeout"],
)
def test_a_temporary_failure_leaves_the_message_for_redelivery(db, failure):
    calls = []

    def handler(event, session) -> None:
        calls.append(event.event_id)
        raise failure

    consumer = consumer_for(db, handler)

    with pytest.raises(StorageUnavailable):
        consumer.process(event_codec.encode(registered()))

    assert len(calls) == 1  # no attempts used up


def test_any_other_programming_error_is_retried_then_dead_lettered(db):
    calls = []

    def handler(event, session) -> None:
        calls.append(event.event_id)
        raise programming_error(psycopg.errors.SyntaxError("syntax error"))

    assert consumer_for(db, handler).process(event_codec.encode(registered())) is False

    assert len(calls) == 3


def test_a_busy_audit_chain_does_not_dead_letter_the_event(db, postgres_url):
    if not postgres_url:
        pytest.skip("the audit chain lock only exists on PostgreSQL")
    consumer = consumer_for(db, partial(audit.record_event, lock_timeout_ms=200))
    body = event_codec.encode(registered())

    with db.engine.connect() as blocker, blocker.begin():
        blocker.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": audit.AUDIT_CHAIN_LOCK_KEY})
        with pytest.raises(StorageUnavailable):
            consumer.process(body)

    assert consumer.process(body) is True  # redelivered once the lock is free
    assert count(db, AuditEntry) == 1


def test_a_column_missing_from_the_schema_does_not_dead_letter_the_event(db, postgres_url):
    if not postgres_url:
        pytest.skip("needs PostgreSQL's error for a missing column")

    def handler(event, session) -> None:
        session.execute(text("SELECT no_such_column FROM audit_log"))

    with pytest.raises(StorageUnavailable):
        consumer_for(db, handler).process(event_codec.encode(registered()))


@pytest.mark.parametrize("failures", [1024, 1_000_000])
def test_the_back_off_stays_capped_after_a_very_long_outage(db, monkeypatch, failures):
    consumer = consumer_for(db, audit.record_event)
    waits: list[float] = []
    monkeypatch.setattr(consumer._stop, "wait", waits.append)
    consumer._failures = failures  # the next failure would need 2 ** failures as a float

    consumer._back_off()

    assert waits == [2.0]
