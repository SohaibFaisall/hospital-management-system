"""The broker topology, declared identically by the relay and by every consumer.

RabbitMQ rejects a re-declaration with different arguments, so queues are described here
as data and nobody declares one by hand. All declarations are idempotent.

Nothing is lost for lack of a consumer: the relay declares the consumer queues itself, so
an event published before a consumer first starts waits in its queue, and an event whose
routing key matches no binding goes to `hms.unrouted` (the events exchange's alternate
exchange) instead of being dropped after the broker's confirm.

A message a consumer rejects is dead-lettered to `hms.dead` with the queue's own name as
routing key, and `<queue>.dead` is bound to exactly that key. (Binding it to the queue's
event keys would send every queue's rejects to `audit.all.dead`, which is bound to `#`.)
"""

from dataclasses import dataclass
from typing import Any

EXCHANGE = "hms.events"
UNROUTED_EXCHANGE = "hms.unrouted"
UNROUTED_QUEUE = "hms.unrouted"
DEAD_EXCHANGE = "hms.dead"


@dataclass(frozen=True)
class QueueDefinition:
    name: str
    bindings: tuple[str, ...]

    @property
    def arguments(self) -> dict[str, Any]:
        # The routing key is the queue's own name, so a rejected message reaches only its
        # own `<queue>.dead` however many queues share a binding pattern.
        return {"x-dead-letter-exchange": DEAD_EXCHANGE, "x-dead-letter-routing-key": self.name}

    @property
    def dead_name(self) -> str:
        return f"{self.name}.dead"


AUDIT_QUEUE = QueueDefinition("audit.all", ("#",))
BILLING_QUEUE = QueueDefinition(
    "billing.admissions",
    (
        "admissions.PatientAdmitted",
        "admissions.PatientTransferred",
        "admissions.PatientDischarged",
        "admissions.AdmissionCancelled",
    ),
)
QUEUES = (AUDIT_QUEUE, BILLING_QUEUE)


def declare(channel: Any) -> None:
    """Declare every exchange, queue and binding on a pika channel."""
    channel.exchange_declare(UNROUTED_EXCHANGE, exchange_type="fanout", durable=True)
    channel.queue_declare(UNROUTED_QUEUE, durable=True)
    channel.queue_bind(UNROUTED_QUEUE, UNROUTED_EXCHANGE)
    channel.exchange_declare(
        EXCHANGE,
        exchange_type="topic",
        durable=True,
        arguments={"alternate-exchange": UNROUTED_EXCHANGE},
    )
    channel.exchange_declare(DEAD_EXCHANGE, exchange_type="topic", durable=True)
    for queue in QUEUES:
        declare_queue(channel, queue)


def declare_queue(channel: Any, queue: QueueDefinition) -> None:
    channel.queue_declare(queue.name, durable=True, arguments=queue.arguments)
    channel.queue_declare(queue.dead_name, durable=True)
    channel.queue_bind(queue.dead_name, DEAD_EXCHANGE, queue.name)
    for key in queue.bindings:
        channel.queue_bind(queue.name, EXCHANGE, key)
