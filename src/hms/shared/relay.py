"""Publishes outbox rows to RabbitMQ, in id order, with publisher confirms.

Guarantees (at-least-once, and in order per database except as noted below):
- A row is marked sent only after the broker confirmed it, in the same transaction that
  read it. A failed publish leaves the row unsent and the next `drain_once` retries it.
  If the process dies between the confirm and the commit the row is published again, so
  consumers must ignore an `event_id` they have already handled (`message_id` carries it).
- Only one relay per database publishes: the leader holds a PostgreSQL advisory lock on a
  dedicated connection for as long as it leads. The others only ask for that lock, every
  `FOLLOWER_POLL_SECONDS`, and one takes over once it is released (`stop()`, or the
  connection or process dying).
- Order can break in one case. The lock and the batch use different connections. If only the
  lock's connection drops while a batch is open, a new leader can start before the old one has
  finished. It skips the rows the old one holds (`skip_locked`) and publishes later rows
  first. No row is lost. Without `skip_locked` it would wait instead: a known follow-up
  (ADR-0013).
- Broker or database trouble is logged and retried with back-off capped at 2 s; it never
  escapes the background thread. Any round that finishes without trouble, even one with
  nothing to send, ends the back-off.
- Nothing can hang a process for ever: the broker connection gives up on a publish blocked by
  a memory or disk alarm after `BLOCKED_CONNECTION_TIMEOUT_SECONDS`, and `stop()` waits at
  most `stop_timeout` seconds for the loop (twice, at worst) before it gives up. A loop that
  could not be joined stays registered, so `start()` cannot launch a second one next to it.
"""

import logging
import threading

import pika
from pika.exceptions import AMQPError
from sqlalchemy import select, text
from sqlalchemy.engine import Connection

from hms.shared import topology
from hms.shared.db import Database
from hms.shared.outbox import OutboxMessage
from hms.shared.time import utcnow

logger = logging.getLogger(__name__)

EXCHANGE = topology.EXCHANGE
DEAD_EXCHANGE = topology.DEAD_EXCHANGE
LEADER_LOCK = "hms.relay"
MAX_BACKOFF_SECONDS = 2.0
FOLLOWER_POLL_SECONDS = 1.0  # how often a relay without the leader lock asks for it
BLOCKED_CONNECTION_TIMEOUT_SECONDS = 10
_BROKER_ERRORS = (AMQPError, OSError)


class Relay:
    def __init__(
        self,
        database: Database,
        rabbitmq_url: str,
        *,
        poll_interval_ms: int = 50,
        batch: int = 100,
        stop_timeout: float = 10.0,
    ) -> None:
        self.database = database
        self.rabbitmq_url = rabbitmq_url
        self.poll_interval = poll_interval_ms / 1000
        self.batch = batch
        self.stop_timeout = stop_timeout
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._drain_lock = threading.Lock()  # drain_once, the loop and stop() never overlap
        self._lock_connection: Connection | None = None
        self._connection: pika.BlockingConnection | None = None
        self._channel: pika.adapters.blocking_connection.BlockingChannel | None = None
        self._failures = 0
        self._following = False  # another relay held the leader lock in the last round

    # -- lifecycle -------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="outbox-relay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=self.stop_timeout)
            if thread.is_alive():
                # Keep it registered: forgetting it would let start() run a second loop.
                logger.error("Outbox relay loop did not stop within %s s", self.stop_timeout)
            else:
                self._thread = None
        if not self._drain_lock.acquire(timeout=self.stop_timeout):
            logger.error("Outbox relay is busy; leaving its broker connection and lock to expire")
            return
        try:
            self._disconnect_broker()
            self._release_leadership()
        finally:
            self._drain_lock.release()

    def _run(self) -> None:
        while not self._stop.is_set():
            sent = 0
            try:
                sent = self.drain_once()
                if sent == 0 and not self._failures:
                    self._keep_connection_alive()
            except Exception:  # the loop must outlive any single failure
                self._failures += 1
                logger.exception("Outbox relay round failed")
            self._stop.wait(self._delay(sent))

    def _delay(self, sent: int) -> float:
        if self._failures:
            # The exponent is capped too: 2 ** 1024 overflows a float.
            return min(MAX_BACKOFF_SECONDS, 0.1 * 2 ** min(self._failures - 1, 10))
        if self._following:
            return FOLLOWER_POLL_SECONDS
        return 0.0 if sent else self.poll_interval

    # -- one round -------------------------------------------------------------------

    def drain_once(self) -> int:
        """Publish up to `batch` unsent rows, in id order. Returns how many were sent and
        confirmed. Rows locked by a former leader's open batch are skipped, not waited for
        (see the module docstring)."""
        with self._drain_lock:
            self._following = not self._is_leader()
            if self._following:
                self._failures = 0
                return 0
            with self.database.session_factory() as session, session.begin():
                rows = session.scalars(
                    select(OutboxMessage)
                    .where(OutboxMessage.sent_at.is_(None))
                    .order_by(OutboxMessage.id)
                    .limit(self.batch)
                    .with_for_update(skip_locked=True)
                ).all()
                if not rows:
                    self._failures = 0
                    return 0
                try:
                    channel = self._open_channel()
                except _BROKER_ERRORS as error:
                    self._broker_failed("connect", error)
                    return 0
                sent = 0
                for row in rows:
                    try:
                        channel.basic_publish(
                            EXCHANGE,
                            row.routing_key,
                            row.body,
                            pika.BasicProperties(
                                delivery_mode=2,
                                content_type="application/json",
                                message_id=row.event_id,
                            ),
                        )
                    except _BROKER_ERRORS as error:
                        self._broker_failed("publish", error)
                        break  # keep order: nothing after an unconfirmed row goes out
                    row.sent_at = utcnow()
                    sent += 1
                if sent == len(rows):
                    self._failures = 0
                return sent  # leaving the block commits exactly the confirmed rows

    def _broker_failed(self, step: str, error: Exception) -> None:
        self._failures += 1
        logger.warning("Outbox relay cannot %s (%s: %s)", step, type(error).__name__, error)
        self._disconnect_broker()

    # -- broker ----------------------------------------------------------------------

    def _open_channel(self) -> pika.adapters.blocking_connection.BlockingChannel:
        if (
            self._connection is not None
            and self._connection.is_open
            and self._channel is not None
            and self._channel.is_open
        ):
            return self._channel
        self._disconnect_broker()
        parameters = pika.URLParameters(self.rabbitmq_url)
        parameters.socket_timeout = 2
        parameters.connection_attempts = 1
        # Without this a broker memory or disk alarm blocks basic_publish for ever.
        parameters.blocked_connection_timeout = BLOCKED_CONNECTION_TIMEOUT_SECONDS
        connection = pika.BlockingConnection(parameters)
        try:
            channel = connection.channel()
            channel.confirm_delivery()
            topology.declare(channel)
        except BaseException:
            _quietly(connection.close)
            raise
        self._connection, self._channel = connection, channel
        return channel

    def _keep_connection_alive(self) -> None:
        """Answer broker heartbeats while idle so the connection is not dropped."""
        with self._drain_lock:
            if self._connection is None:
                return
            try:
                self._connection.process_data_events(0)
            except _BROKER_ERRORS as error:
                self._broker_failed("keep the connection alive", error)

    def _disconnect_broker(self) -> None:
        connection, self._connection, self._channel = self._connection, None, None
        if connection is not None:
            _quietly(connection.close)

    # -- leadership ------------------------------------------------------------------

    def _is_leader(self) -> bool:
        if self.database.engine.dialect.name != "postgresql":
            return True  # SQLite (unit tests) has one process and no advisory locks
        if self._lock_connection is not None:
            try:
                self._lock_connection.execute(text("SELECT 1"))
                return True
            except Exception:
                # The connection died, and with it the lock. Compete for it again.
                logger.warning("Outbox relay lost its leader connection")
                self._release_leadership()
        connection = self.database.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        try:
            acquired = connection.execute(
                text("SELECT pg_try_advisory_lock(hashtext(:name))"), {"name": LEADER_LOCK}
            ).scalar()
        except BaseException:
            _quietly(connection.close)
            raise
        if not acquired:
            connection.close()
            return False
        self._lock_connection = connection
        return True

    def _release_leadership(self) -> None:
        connection, self._lock_connection = self._lock_connection, None
        if connection is None:
            return
        try:
            connection.execute(
                text("SELECT pg_advisory_unlock(hashtext(:name))"), {"name": LEADER_LOCK}
            )
        except Exception:
            # Cannot unlock: drop the physical connection instead, which frees the lock.
            _quietly(connection.invalidate)
        _quietly(connection.close)


def _quietly(call) -> None:
    try:
        call()
    except Exception:
        logger.debug("Ignored an error while cleaning up", exc_info=True)
