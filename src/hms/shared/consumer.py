"""A RabbitMQ consumer: one database transaction per message, retried, then dead-lettered.

Delivery is at-least-once, so handlers must be idempotent by `event_id` (the audit log and
the billing inbox are). For each message, in this order:

1. Decode the body. Any failure to decode (unknown event name, malformed JSON, missing or
   mistyped fields) means the message is poison: retrying cannot change its bytes, so it is
   dead-lettered at once.
2. Run the handler in its own transaction, up to `attempts` times with a short pause. Each
   failed attempt rolls back, so nothing it wrote survives.
3. Acknowledge after the commit. If the process dies before that, the broker redelivers.
   A message that is out of attempts is rejected without requeue and the queue's
   dead-letter settings (see `topology`) move it to `<queue>.dead`.

A temporary failure is not the message's fault: an unreachable database, an exhausted
connection pool, a busy audit chain or a schema that has not been migrated yet. For these
`process` raises `StorageUnavailable` without using up attempts, `run_forever` closes the
channel so the broker redelivers the message, logs it and backs off before consuming again.
Nothing replays dead letters, so dead-lettering such a message would lose it.

`process` does the work for one body and needs no broker; it returns False when the message
must be dead-lettered. `run_forever` is the loop around it for a worker process started on
its own: such a process must import `hms.main` (or the modules' `events` modules) first, or
`decode` will not know the event classes and every message will be dead-lettered.
"""

import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import pika
import psycopg
from pika.exceptions import AMQPError
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from hms.shared import event_codec, topology
from hms.shared.db import Database
from hms.shared.errors import ServiceUnavailableError
from hms.shared.events import DomainEvent

logger = logging.getLogger(__name__)

RETRY_PAUSE_SECONDS = 0.2
MAX_BACKOFF_SECONDS = 2.0
_POLL_SECONDS = 0.5  # how often an idle consume loop looks at the stop flag
_BROKER_ERRORS = (AMQPError, OSError)
_UNDECODABLE = (event_codec.UnknownEventError, KeyError, TypeError, ValueError, RecursionError)
# json.JSONDecodeError and UnicodeDecodeError are ValueErrors; RecursionError is what a body
# nested thousands of levels deep makes the JSON parser raise


# A migration that has not run yet: it will, and then the same message succeeds.
_UNMIGRATED_SCHEMA = (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn)


class StorageUnavailable(Exception):
    """The database failed, not the message: it must be redelivered, never dead-lettered.

    `process` raises it for connection-level failures (OperationalError, InterfaceError, an
    invalidated connection), an exhausted connection pool, ServiceUnavailableError (the audit
    chain lock timed out) and a missing table or column. They do not count against
    `attempts`, because a message that arrives during an outage is no more broken than one
    that arrives after it.
    """


def _is_infrastructure_failure(error: Exception) -> bool:
    if isinstance(
        error, OperationalError | InterfaceError | PoolTimeoutError | ServiceUnavailableError
    ):
        return True
    return isinstance(error, DBAPIError) and (
        error.connection_invalidated or isinstance(error.orig, _UNMIGRATED_SCHEMA)
    )


class Consumer:
    def __init__(
        self,
        database: Database,
        rabbitmq_url: str,
        *,
        queue: topology.QueueDefinition,
        handler: Callable[[DomainEvent, Session], None],
        prefetch: int = 1,
        attempts: int = 3,
        retry_pause: float = RETRY_PAUSE_SECONDS,
    ) -> None:
        self.database = database
        self.rabbitmq_url = rabbitmq_url
        self.queue = queue
        self.handler = handler
        self.prefetch = prefetch
        self.attempts = attempts
        self.retry_pause = retry_pause
        self._stop = threading.Event()
        self._failures = 0  # consecutive failed rounds: sets the back-off

    # -- one message -----------------------------------------------------------------

    def process(self, body: bytes) -> bool:
        """Handle one message body. False means it must be dead-lettered.

        Raises `StorageUnavailable` when the database, not the message, is at fault; the
        caller must leave the message unacknowledged so the broker redelivers it.
        """
        try:
            event = event_codec.decode(body)
        except _UNDECODABLE as error:
            self._dead_letter(_event_id_of(body), f"undecodable: {type(error).__name__}: {error}")
            return False
        reason = ""
        for attempt in range(1, self.attempts + 1):
            try:
                with self.database.session_factory.begin() as session:
                    self.handler(event, session)
                return True  # committed
            except Exception as error:  # the session has rolled back
                if _is_infrastructure_failure(error):
                    raise StorageUnavailable(f"{type(error).__name__}: {error}") from error
                reason = f"{type(error).__name__}: {error}"
                logger.warning(
                    "Queue %s: handler failed on event %s (attempt %d of %d): %s",
                    self.queue.name,
                    event.event_id,
                    attempt,
                    self.attempts,
                    reason,
                )
                if attempt < self.attempts:
                    time.sleep(self.retry_pause)
        self._dead_letter(event.event_id, f"handler failed {self.attempts} times: {reason}")
        return False

    def _dead_letter(self, event_id: str | None, reason: str) -> None:
        logger.error(
            "Queue %s: dead-lettering event %s: %s",
            self.queue.name,
            event_id or "(unknown)",
            reason,
        )

    # -- the loop --------------------------------------------------------------------

    def run_forever(self) -> None:
        """Consume until `stop()`. Broker trouble is logged and retried with back-off."""
        self._failures = 0
        while not self._stop.is_set():
            try:
                self._consume()
                self._failures = 0
            except StorageUnavailable as error:
                logger.error(
                    "Queue %s: database outage or busy, message left for redelivery (%s)",
                    self.queue.name,
                    error,
                )
                self._back_off()
            except _BROKER_ERRORS as error:
                logger.warning(
                    "Queue %s: lost the broker (%s: %s)",
                    self.queue.name,
                    type(error).__name__,
                    error,
                )
                self._back_off()
            except Exception:  # the loop must outlive anything unforeseen
                logger.exception("Queue %s: unexpected error in the consumer loop", self.queue.name)
                self._back_off()

    def _back_off(self) -> None:
        self._failures += 1
        # The exponent is capped too: 2 ** 1024 overflows a float.
        self._stop.wait(min(MAX_BACKOFF_SECONDS, 0.1 * 2 ** min(self._failures - 1, 10)))

    def stop(self) -> None:
        self._stop.set()

    def _consume(self) -> None:
        parameters = pika.URLParameters(self.rabbitmq_url)
        parameters.socket_timeout = 2
        parameters.connection_attempts = 1
        connection = pika.BlockingConnection(parameters)
        try:
            channel = connection.channel()
            topology.declare(channel)  # idempotent; the only place queues are declared
            channel.basic_qos(prefetch_count=self.prefetch)
            for method, _properties, body in channel.consume(
                self.queue.name, inactivity_timeout=_POLL_SECONDS
            ):
                if self._stop.is_set():
                    break  # an unacknowledged delivery is requeued when the channel closes
                if method is None:
                    self._failures = 0  # connected and nothing failed: the trouble is over
                    continue  # idle: the timeout lets us look at the stop flag
                if self.process(body):
                    self._ack(channel, method.delivery_tag)
                else:
                    self._reject(channel, method.delivery_tag)
                self._failures = 0  # the message was settled, so database and broker work
        finally:
            _quietly(connection.close)

    def _ack(self, channel: Any, delivery_tag: int) -> None:
        channel.basic_ack(delivery_tag)

    def _reject(self, channel: Any, delivery_tag: int) -> None:
        """Without requeue: the broker dead-letters it to `<queue>.dead`."""
        channel.basic_nack(delivery_tag, requeue=False)


def _event_id_of(body: bytes) -> str | None:
    """Best effort, for the log line only."""
    try:
        event_id = json.loads(body)["event_id"]
    except Exception:
        return None
    return event_id if isinstance(event_id, str) else None


def _quietly(call: Callable[[], Any]) -> None:
    try:
        call()
    except Exception:
        logger.debug("Ignored an error while cleaning up", exc_info=True)
