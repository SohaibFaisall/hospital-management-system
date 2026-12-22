"""A background consumer process: `python -m hms.worker {audit|billing}`.

`audit` consumes the `audit.all` queue and chains every event into the audit log
(`audit.record_event`, idempotent by event id), one transaction per message. It is the other
half of M-async and of the services: events go to an outbox, a relay publishes them, and this
process records them. Several may run, as the chain lock serialises their writes, but then
entries are not necessarily chained in queue order: only a single worker, with its prefetch
of one, keeps that order.

`billing` consumes `billing.admissions` and runs the billing saga, the part of the Billing
service that reacts to admissions. Each message is one transaction: the billing change, the
inbox entry and any follow-up event (such as `InvoiceIssued`) in Billing's outbox, which the
Billing service's relay publishes.

A transfer, discharge or cancellation that finds no billing account is out of order: its
admission was dead-lettered, or has not been handled yet. It changes nothing, is tried again
and then goes to `billing.admissions.dead`. Once the cause is fixed, replay the dead letters
in their original order, each admission before the events that followed it. Run exactly one
billing worker, so that the queue's order is kept.

The process stops cleanly on SIGTERM (what `docker stop` sends) and SIGINT: the message being
handled is finished and acknowledged, then the loop ends.
"""

import argparse
import logging
import signal
import sys
from collections.abc import Sequence
from functools import partial
from types import FrameType
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

import hms.main  # noqa: F401  (importing it registers every module's events with the codec)
from hms.config import Settings, get_settings
from hms.modules.admissions.events import (
    AdmissionCancelled,
    PatientDischarged,
    PatientTransferred,
)
from hms.modules.audit import service as audit
from hms.modules.billing.models import BillingAccount, ProcessedEvent
from hms.modules.billing.service import BillingSaga
from hms.shared import topology
from hms.shared.consumer import Consumer
from hms.shared.db import Database
from hms.shared.events import DomainEvent, EventBus
from hms.shared.outbox import OutboxWriter

logger = logging.getLogger("hms.worker")


def _worker_database(settings: Settings) -> Database:
    # One connection is enough for a prefetch of one; the pool defaults would only reserve more.
    return Database(settings.database_url, pool_size=2, max_overflow=0)


def build_audit_consumer(settings: Settings) -> Consumer:
    return Consumer(
        _worker_database(settings),
        settings.rabbitmq_url,
        queue=topology.AUDIT_QUEUE,
        handler=partial(audit.record_event, lock_timeout_ms=settings.audit_lock_timeout_ms),
        prefetch=1,
    )


class NoBillingAccountError(Exception):
    """An event for a stay that Billing has no account for: its admission is missing."""


def _require_account(event: DomainEvent, session: Session) -> None:
    """Refuse an event the saga would skip for want of an account, before it reaches the
    inbox. The monolith does skip: it has admissions made before billing existed. The split
    databases start empty, so here a missing account means a missing admission."""
    if not isinstance(event, PatientTransferred | PatientDischarged | AdmissionCancelled):
        return
    if session.get(ProcessedEvent, event.event_id) is not None:
        return  # a duplicate, which the inbox ignores
    account = select(BillingAccount.id).where(BillingAccount.admission_id == event.admission_id)
    if session.scalar(account) is None:
        raise NoBillingAccountError(f"No billing account for admission {event.admission_id}")


def build_billing_consumer(settings: Settings) -> Consumer:
    bus = EventBus()
    BillingSaga(bus, settings.billing_currency, ZoneInfo(settings.hospital_timezone)).register()
    # For the saga's own events. `deliver` skips catch-alls, so the incoming event is not
    # written to the outbox a second time.
    bus.subscribe_all(OutboxWriter("billing"))

    def handle(event: DomainEvent, session: Session) -> None:
        _require_account(event, session)
        bus.deliver(event, session)

    return Consumer(
        _worker_database(settings),
        settings.rabbitmq_url,
        queue=topology.BILLING_QUEUE,
        handler=handle,
        prefetch=1,
    )


BUILDERS = {"audit": build_audit_consumer, "billing": build_billing_consumer}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hms.worker", description=__doc__)
    parser.add_argument("worker", choices=list(BUILDERS))
    worker = parser.parse_args(argv).worker

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("pika").setLevel(logging.WARNING)  # it logs every connection at INFO
    consumer = BUILDERS[worker](get_settings())

    def stop(signum: int, _frame: FrameType | None) -> None:
        logger.info("Received %s: stopping after the current message", signal.Signals(signum).name)
        consumer.stop()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logger.info("%s worker consuming %s", worker.capitalize(), consumer.queue.name)
    consumer.run_forever()
    consumer.database.engine.dispose()
    logger.info("%s worker stopped", worker.capitalize())
    return 0


if __name__ == "__main__":
    sys.exit(main())
