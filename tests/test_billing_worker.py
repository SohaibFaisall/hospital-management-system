"""`python -m hms.worker billing`: the saga, fed from the `billing.admissions` queue.

`Consumer.process` needs no broker, so these run on SQLite and PostgreSQL alike.
"""

import signal
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text

from hms import worker
from hms.config import Settings
from hms.modules.admissions.events import PatientAdmitted, PatientDischarged
from hms.modules.billing.models import AccountStatus, BillingAccount, ChargeLine
from hms.modules.billing.service import seed_default_tariffs
from hms.shared import event_codec, topology
from hms.shared.consumer import Consumer
from hms.shared.db import Database
from hms.shared.outbox import OutboxMessage

CLEARED = (
    "outbox, billing_processed_events, billing_payments, billing_charge_lines,"
    " billing_stay_segments, billing_accounts, tariffs"
)

ADMITTED = PatientAdmitted(
    occurred_at=datetime(2026, 3, 4, 10, tzinfo=UTC),
    actor="nurse",
    admission_id="adm-1",
    patient_id="p1",
    ward_id="w",
    ward_type="general",
    bed_id="b1",
    attending_practitioner_id=None,
)
DISCHARGED = PatientDischarged(
    occurred_at=datetime(2026, 3, 6, 10, tzinfo=UTC),
    actor="nurse",
    admission_id="adm-1",
    patient_id="p1",
    bed_id="b1",
    disposition="home",
)


@pytest.fixture
def consumer(postgres_url: str | None, tmp_path) -> Iterator[Consumer]:
    """The worker's own consumer, on an empty database with no tariffs yet."""
    url = postgres_url or f"sqlite:///{(tmp_path / 'billing.db').as_posix()}"
    billing = worker.build_billing_consumer(Settings(database_url=url))
    if postgres_url:
        with billing.database.engine.begin() as connection:
            connection.execute(text(f"TRUNCATE {CLEARED} RESTART IDENTITY CASCADE"))
    else:
        billing.database.create_schema()
    billing.retry_pause = 0.01
    yield billing
    billing.database.engine.dispose()


def seed(database: Database) -> None:
    with database.session_factory.begin() as session:
        seed_default_tariffs(session)


def state(database: Database) -> tuple:
    with database.session_factory() as session:
        accounts = [
            (a.admission_id, a.status, a.total_minor)
            for a in session.scalars(select(BillingAccount))
        ]
        lines = session.scalar(select(func.count()).select_from(ChargeLine))
        outbox = [
            (row.routing_key, row.event_id)
            for row in session.scalars(select(OutboxMessage).order_by(OutboxMessage.id))
        ]
    return accounts, lines, outbox


def test_the_billing_consumer_reads_the_billing_queue_one_message_at_a_time(consumer):
    assert consumer.queue is topology.BILLING_QUEUE
    assert consumer.prefetch == 1


def test_a_stay_gives_one_invoice_and_sends_only_invoice_issued_to_the_outbox(consumer):
    seed(consumer.database)

    assert consumer.process(event_codec.encode(ADMITTED)) is True
    assert consumer.process(event_codec.encode(DISCHARGED)) is True

    accounts, _, outbox = state(consumer.database)
    assert accounts == [("adm-1", AccountStatus.INVOICED, 25_000 + 2 * 40_000)]
    assert [key for key, _ in outbox] == ["billing.InvoiceIssued"]  # no admissions events


def test_the_same_events_twice_change_nothing(consumer):
    seed(consumer.database)
    bodies = [event_codec.encode(ADMITTED), event_codec.encode(DISCHARGED)]
    for body in bodies:
        assert consumer.process(body) is True
    before = state(consumer.database)

    for body in bodies:
        assert consumer.process(body) is True

    assert state(consumer.database) == before


def test_a_missing_tariff_is_dead_lettered_after_three_attempts(consumer, caplog):
    with caplog.at_level("WARNING", logger="hms.shared.consumer"):
        assert consumer.process(event_codec.encode(ADMITTED)) is False

    assert "attempt 3 of 3" in caplog.text and "No billing tariff" in caplog.text
    assert state(consumer.database) == ([], 0, [])


def test_the_billing_worker_stops_cleanly_on_a_signal(monkeypatch):
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    monkeypatch.setattr(worker, "get_settings", lambda: Settings(database_url="sqlite://"))
    consumed: list[str] = []

    def run_until_signalled(self: Consumer) -> None:
        consumed.append(self.queue.name)
        signal.raise_signal(signal.SIGTERM)
        assert self._stop.is_set()

    monkeypatch.setattr(Consumer, "run_forever", run_until_signalled)
    try:
        assert worker.main(["billing"]) == 0
    finally:
        for number, handler in saved.items():
            signal.signal(number, handler)
    assert consumed == ["billing.admissions"]
