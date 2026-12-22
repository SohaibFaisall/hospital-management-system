"""The relay publishes outbox rows to RabbitMQ in order, once, and survives outages.

Tests that need a broker use the `rabbitmq_url` fixture (HMS_TEST_RABBITMQ_URL).
"""

import threading
import time
import uuid
from collections.abc import Iterator

import pika
import pytest
from pika.exceptions import AMQPConnectionError, NackError
from sqlalchemy import func, select, text

from hms.modules.patients.events import PatientRegistered
from hms.shared import event_codec, topology
from hms.shared import relay as relay_module
from hms.shared.db import Database
from hms.shared.events import EventBus
from hms.shared.outbox import OutboxMessage, OutboxWriter
from hms.shared.relay import DEAD_EXCHANGE, EXCHANGE, Relay

CLOSED_PORT_URL = "amqp://hms:hms_local_dev@127.0.0.1:1/"
# Waits end as soon as their condition holds; the limit only stops a broken test hanging.
PATIENCE_SECONDS = 30.0


def write_events(database: Database, count: int) -> list[str]:
    bus = EventBus()
    bus.subscribe_all(OutboxWriter("patients"))
    events = [PatientRegistered(patient_id=f"p{n}", mrn=f"MRN-{n}") for n in range(count)]
    for event in events:  # one transaction each, as separate requests would be
        with database.session_factory.begin() as session:
            bus.publish(event, session)
    return [event.event_id for event in events]


def unsent_count(database: Database) -> int:
    with database.session_factory() as session:
        return session.scalar(
            select(func.count()).select_from(OutboxMessage).where(OutboxMessage.sent_at.is_(None))
        )


class BoundQueue:
    """A queue bound to `#` on the events exchange, read with basic_get."""

    def __init__(self, url: str) -> None:
        self.connection = pika.BlockingConnection(pika.URLParameters(url))
        self.channel = self.connection.channel()
        topology.declare(self.channel)
        self.name = f"test-{uuid.uuid4()}"
        self.channel.queue_declare(self.name, exclusive=True, auto_delete=True)
        self.channel.queue_bind(self.name, EXCHANGE, "#")

    def receive(self, count: int, timeout: float = PATIENCE_SECONDS) -> list[tuple]:
        """Up to `count` (message_id, routing_key, delivery_mode, body) tuples."""
        received: list[tuple] = []
        deadline = time.monotonic() + timeout
        while len(received) < count and time.monotonic() < deadline:
            method, properties, body = self.channel.basic_get(self.name, auto_ack=True)
            if method is None:
                time.sleep(0.02)
                continue
            received.append(
                (properties.message_id, method.routing_key, properties.delivery_mode, body)
            )
        return received

    def close(self) -> None:
        self.connection.close()


@pytest.fixture
def queue(rabbitmq_url: str) -> Iterator[BoundQueue]:
    test_queue = BoundQueue(rabbitmq_url)
    yield test_queue
    test_queue.close()


def test_relay_publishes_in_id_order_and_marks_sent(database, rabbitmq_url, queue):
    event_ids = write_events(database, 5)
    relay = Relay(database, rabbitmq_url)
    try:
        assert relay.drain_once() == 5
    finally:
        relay.stop()

    received = queue.receive(5)
    assert [message[0] for message in received] == event_ids
    assert {message[1] for message in received} == {"patients.PatientRegistered"}
    assert {message[2] for message in received} == {2}  # persistent
    assert event_codec.decode(received[0][3]).event_id == event_ids[0]
    with database.session_factory() as session:
        assert all(row.sent_at is not None for row in session.scalars(select(OutboxMessage)))
    assert unsent_count(database) == 0


def broker_channel(url: str):
    connection = pika.BlockingConnection(pika.URLParameters(url))
    return connection, connection.channel()


@pytest.fixture
def clean_topology(rabbitmq_url: str):
    """Declares the real topology and empties its queues before and after the test."""
    connection, channel = broker_channel(rabbitmq_url)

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


def test_an_event_published_before_any_consumer_exists_waits_in_its_queue(
    database, rabbitmq_url, clean_topology
):
    event_ids = write_events(database, 2)
    relay = Relay(database, rabbitmq_url)
    try:
        assert relay.drain_once() == 2
    finally:
        relay.stop()

    waiting = []
    while (message := clean_topology.basic_get(topology.AUDIT_QUEUE.name, auto_ack=True))[0]:
        waiting.append(message[1].message_id)
    assert waiting == event_ids


def test_an_event_matching_no_binding_is_kept_in_the_unrouted_queue(
    database, rabbitmq_url, clean_topology
):
    relay = Relay(database, rabbitmq_url)
    write_events(database, 1)
    assert relay.drain_once() == 1  # connects, which declares the topology
    clean_topology.queue_purge(topology.AUDIT_QUEUE.name)
    event_ids = write_events(database, 1)
    clean_topology.queue_unbind(topology.AUDIT_QUEUE.name, topology.EXCHANGE, "#")
    try:
        assert relay.drain_once() == 1  # confirmed by the broker...
    finally:
        relay.stop()
        clean_topology.queue_bind(topology.AUDIT_QUEUE.name, topology.EXCHANGE, "#")

    method, properties, _ = clean_topology.basic_get(topology.UNROUTED_QUEUE, auto_ack=True)
    assert method is not None  # ...and kept, not dropped
    assert properties.message_id == event_ids[0]


def test_declaring_the_topology_twice_is_harmless(rabbitmq_url):
    connection, channel = broker_channel(rabbitmq_url)
    try:
        topology.declare(channel)
        topology.declare(channel)
    finally:
        connection.close()


def test_relay_declares_both_exchanges(database, rabbitmq_url):
    relay = Relay(database, rabbitmq_url)
    write_events(database, 1)
    try:
        relay.drain_once()
    finally:
        relay.stop()
    connection = pika.BlockingConnection(pika.URLParameters(rabbitmq_url))
    try:
        channel = connection.channel()
        # passive declare raises if the exchange is missing or declared differently
        channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True, passive=True)
        channel.exchange_declare(DEAD_EXCHANGE, exchange_type="topic", durable=True, passive=True)
    finally:
        connection.close()


def wait_until_sent(database: Database, timeout: float = PATIENCE_SECONDS) -> None:
    deadline = time.monotonic() + timeout
    while unsent_count(database) and time.monotonic() < deadline:
        time.sleep(0.05)


def test_only_one_relay_per_database_publishes(database, rabbitmq_url, queue, postgres_url):
    if not postgres_url:
        pytest.skip("leader election uses a PostgreSQL advisory lock")
    event_ids = write_events(database, 50)
    first = Relay(database, rabbitmq_url, batch=7)
    second = Relay(database, rabbitmq_url, batch=7)
    try:
        first.start()
        second.start()
        wait_until_sent(database)
    finally:
        first.stop()
        second.stop()

    received = queue.receive(50)
    assert [message[0] for message in received] == event_ids  # each once, in order
    assert queue.receive(1, timeout=0.5) == []  # and nothing twice


def test_a_relay_without_the_lock_publishes_nothing_until_the_leader_stops(
    database, rabbitmq_url, postgres_url
):
    if not postgres_url:
        pytest.skip("leader election uses a PostgreSQL advisory lock")
    write_events(database, 3)
    leader = Relay(database, rabbitmq_url)
    follower = Relay(database, rabbitmq_url)
    try:
        assert leader.drain_once() == 3
        write_events(database, 2)
        assert follower.drain_once() == 0  # the leader holds the lock
        assert unsent_count(database) == 2
        leader.stop()  # releases it
        assert follower.drain_once() == 2
    finally:
        leader.stop()
        follower.stop()


def test_relay_survives_broker_outage(database, rabbitmq_url, queue):
    event_ids = write_events(database, 3)
    broken = Relay(database, CLOSED_PORT_URL)
    try:
        assert broken.drain_once() == 0  # does not raise
        assert unsent_count(database) == 3
    finally:
        broken.stop()

    healthy = Relay(database, rabbitmq_url)
    try:
        assert healthy.drain_once() == 3
    finally:
        healthy.stop()
    assert [message[0] for message in queue.receive(3)] == event_ids


def test_the_background_loop_keeps_running_through_an_outage(database):
    write_events(database, 1)
    relay = Relay(database, CLOSED_PORT_URL, poll_interval_ms=10)
    try:
        relay.start()
        time.sleep(0.8)
        assert relay._thread is not None and relay._thread.is_alive()
        assert unsent_count(database) == 1
    finally:
        relay.stop()


class FlakyChannel:
    """Confirms every publish except the one numbered `fail_on` (1-based)."""

    def __init__(self, fail_on: int | None) -> None:
        self.fail_on = fail_on
        self.published: list[str] = []

    def basic_publish(self, exchange, routing_key, body, properties) -> None:
        if len(self.published) + 1 == self.fail_on:
            self.fail_on = None
            raise NackError([])
        self.published.append(properties.message_id)


def test_a_row_is_marked_sent_only_when_the_broker_confirmed_it(database):
    event_ids = write_events(database, 5)
    channel = FlakyChannel(fail_on=3)
    relay = Relay(database, CLOSED_PORT_URL)
    relay._open_channel = lambda: channel

    try:
        assert relay.drain_once() == 2  # the third publish was nacked
        assert channel.published == event_ids[:2]
        with database.session_factory() as session:
            sent = [row.event_id for row in session.scalars(select(OutboxMessage)) if row.sent_at]
        assert sent == event_ids[:2]

        assert relay.drain_once() == 3  # the retry continues where it stopped, in order
        assert channel.published == event_ids
    finally:
        relay.stop()  # or the leader lock outlives the test


def test_an_unexpected_error_in_a_round_does_not_end_the_loop(database):
    class Exploding(Relay):
        def drain_once(self) -> int:
            raise RuntimeError("database went away")

    relay = Exploding(database, CLOSED_PORT_URL, poll_interval_ms=10)
    try:
        relay.start()
        time.sleep(0.4)
        assert relay._thread is not None and relay._thread.is_alive()
    finally:
        relay.stop()


def test_the_database_fixture_is_clean(database):
    with database.engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM outbox")).scalar() == 0


# --- Process-level robustness (no broker needed) --------------------------------


def test_stop_does_not_wait_forever_for_a_publish_that_never_returns(database):
    relay = Relay(database, CLOSED_PORT_URL, stop_timeout=0.3)
    assert relay._drain_lock.acquire(blocking=False)  # a publish stuck on a blocked broker
    stopper = threading.Thread(target=relay.stop, daemon=True)
    try:
        stopper.start()
        stopper.join(timeout=PATIENCE_SECONDS)
        assert not stopper.is_alive()  # it gave up on the lock, which is still held
    finally:
        relay._drain_lock.release()


def test_stop_passes_the_relays_stop_timeout_to_both_of_its_waits(database):
    waited = []

    class RecordingThread:
        def join(self, timeout=None):
            waited.append(("join", timeout))

        def is_alive(self):
            return False

    class RecordingLock:
        def acquire(self, timeout=None):
            waited.append(("lock", timeout))
            return False

    relay = Relay(database, CLOSED_PORT_URL, stop_timeout=123.0)
    relay._thread, relay._drain_lock = RecordingThread(), RecordingLock()

    relay.stop()

    assert waited == [("join", 123.0), ("lock", 123.0)]


def test_a_follower_asks_for_the_lock_once_a_second():
    assert relay_module.FOLLOWER_POLL_SECONDS == 1.0


def test_a_stop_that_timed_out_keeps_its_thread_so_start_cannot_double_the_loop(
    database, monkeypatch
):
    entered, release = threading.Event(), threading.Event()
    relay = Relay(database, CLOSED_PORT_URL, stop_timeout=0.2)

    def stuck_round() -> int:
        entered.set()
        release.wait(2 * PATIENCE_SECONDS)
        return 0

    monkeypatch.setattr(relay, "drain_once", stuck_round)
    relay.start()
    try:
        assert entered.wait(PATIENCE_SECONDS)
        relay.stop()  # the loop is stuck inside drain_once and cannot be joined
        stuck = relay._thread
        assert stuck is not None and stuck.is_alive()

        relay.start()

        assert relay._thread is stuck  # no second loop
        assert sum(t.name == "outbox-relay" and t.is_alive() for t in threading.enumerate()) == 1
    finally:
        release.set()
        stuck.join(timeout=5)


def test_the_connection_gives_up_on_a_broker_that_blocks_publishers(database, monkeypatch):
    seen = []

    def refuse(parameters):
        seen.append(parameters)
        raise AMQPConnectionError("stop here")

    monkeypatch.setattr(pika, "BlockingConnection", refuse)
    relay = Relay(database, CLOSED_PORT_URL)

    with pytest.raises(AMQPConnectionError):
        relay._open_channel()

    assert seen[0].blocked_connection_timeout  # a memory or disk alarm cannot hang a publish


def test_an_empty_round_resets_the_failure_count(database):
    relay = Relay(database, CLOSED_PORT_URL)
    relay._failures = 4  # e.g. a keep-alive failed while idle

    try:
        assert relay.drain_once() == 0  # nothing to send, nothing went wrong
    finally:
        relay.stop()  # or the leader lock outlives the test

    assert relay._failures == 0


@pytest.mark.parametrize("failures", [1025, 1_000_000])
def test_the_back_off_stays_capped_after_a_very_long_outage(database, failures):
    relay = Relay(database, CLOSED_PORT_URL)
    relay._failures = failures  # 0.1 * 2 ** 1024 no longer fits in a float

    assert relay._delay(0) == 2.0


# --- Followers (the relays that do not hold the leader lock) ----------------------


def wait_until(condition, timeout: float = PATIENCE_SECONDS) -> bool:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.02)
    return condition()


def test_a_follower_asks_for_the_lock_about_once_a_second(database):
    asked: list[float] = []
    relay = Relay(database, CLOSED_PORT_URL, poll_interval_ms=10)
    relay._is_leader = lambda: bool(asked.append(time.monotonic()))  # never the leader
    relay.start()
    try:
        assert wait_until(lambda: len(asked) >= 2)
        assert asked[1] - asked[0] >= 0.8  # not the leader's 10 ms
    finally:
        relay.stop()


def test_stop_wakes_a_follower_in_the_middle_of_its_wait(database, monkeypatch):
    monkeypatch.setattr(relay_module, "FOLLOWER_POLL_SECONDS", 10 * PATIENCE_SECONDS)
    asked: list[bool] = []
    relay = Relay(database, CLOSED_PORT_URL, stop_timeout=PATIENCE_SECONDS)
    relay._is_leader = lambda: bool(asked.append(True))  # never the leader
    relay.start()
    try:
        assert wait_until(lambda: asked)
    finally:
        relay.stop()

    assert relay._thread is None  # joined; a loop still sleeping would have been kept


def test_the_leader_keeps_the_configured_poll_interval(database, monkeypatch):
    # At the follower's pace the rounds below would take far longer than the test waits.
    monkeypatch.setattr(relay_module, "FOLLOWER_POLL_SECONDS", 10 * PATIENCE_SECONDS)
    rounds: list[int] = []
    relay = Relay(database, CLOSED_PORT_URL, poll_interval_ms=10)
    relay._is_leader = lambda: not rounds.append(1)  # always the leader, nothing to send
    relay.start()
    try:
        assert wait_until(lambda: len(rounds) >= 10)
    finally:
        relay.stop()


def test_a_follower_takes_over_after_the_leader_stops(database, postgres_url):
    if not postgres_url:
        pytest.skip("leader election uses a PostgreSQL advisory lock")
    channel = FlakyChannel(fail_on=None)  # confirms everything: no broker needed
    leader = Relay(database, CLOSED_PORT_URL)
    follower = Relay(database, CLOSED_PORT_URL)
    leader._open_channel = follower._open_channel = lambda: channel
    try:
        leader.start()
        first = write_events(database, 1)
        assert wait_until(lambda: unsent_count(database) == 0)  # the leader holds the lock
        follower.start()
        assert wait_until(lambda: follower._following)  # it has asked for the lock and lost
        leader.stop()
        second = write_events(database, 1)

        assert wait_until(lambda: unsent_count(database) == 0)
    finally:
        leader.stop()
        follower.stop()
    assert channel.published == first + second
