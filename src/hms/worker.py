"""A background consumer process: `python -m hms.worker {audit|billing}`.

`audit` consumes the `audit.all` queue and chains every event into the audit log
(`audit.record_event`, idempotent by event id), one transaction per message. It is the other
half of M-async: the monolith writes events to its outbox, the relay publishes them, and this
process records them. Run as many as you like; the chain lock serialises them, and the
prefetch of one keeps the order of the queue.

`billing` is the consumer of the split-up services (Phase 2, Task 7) and does not exist yet.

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

import hms.main  # noqa: F401  (importing it registers every module's events with the codec)
from hms.config import Settings, get_settings
from hms.modules.audit import service as audit
from hms.shared import topology
from hms.shared.consumer import Consumer
from hms.shared.db import Database

logger = logging.getLogger("hms.worker")

NOT_AVAILABLE = {
    "billing": (
        "the billing worker is not available until the services split: in the monolith, "
        "billing is a synchronous subscriber and has no queue to consume"
    ),
}


def build_audit_consumer(settings: Settings) -> Consumer:
    # One connection is enough for a prefetch of one; the pool defaults would only reserve more.
    database = Database(settings.database_url, pool_size=2, max_overflow=0)
    return Consumer(
        database,
        settings.rabbitmq_url,
        queue=topology.AUDIT_QUEUE,
        handler=partial(audit.record_event, lock_timeout_ms=settings.audit_lock_timeout_ms),
        prefetch=1,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hms.worker", description=__doc__)
    parser.add_argument("worker", choices=["audit", "billing"])
    worker = parser.parse_args(argv).worker
    if worker in NOT_AVAILABLE:
        print(f"hms.worker {worker}: {NOT_AVAILABLE[worker]}", file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("pika").setLevel(logging.WARNING)  # it logs every connection at INFO
    consumer = build_audit_consumer(get_settings())

    def stop(signum: int, _frame: FrameType | None) -> None:
        logger.info("Received %s: stopping after the current message", signal.Signals(signum).name)
        consumer.stop()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logger.info("Audit worker consuming %s", topology.AUDIT_QUEUE.name)
    consumer.run_forever()
    consumer.database.engine.dispose()
    logger.info("Audit worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
