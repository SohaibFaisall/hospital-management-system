"""`python -m hms.worker billing`: the saga, fed from the `billing.admissions` queue.

`Consumer.process` needs no broker, so these run on SQLite and PostgreSQL alike.
"""

import signal
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from itertools import permutations

import pytest
from sqlalchemy import func, select, text

from hms import worker
from hms.config import Settings
from hms.modules.admissions.events import (
    AdmissionCancelled,
    PatientAdmitted,
    PatientDischarged,
    PatientTransferred,
)
from hms.modules.billing.models import (
    AccountStatus,
    BillingAccount,
    ChargeLine,
    ProcessedEvent,
)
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


TRANSFERRED = PatientTransferred(
    occurred_at=datetime(2026, 3, 5, 10, tzinfo=UTC),
    actor="nurse",
    admission_id="adm-1",
    patient_id="p1",
    from_bed_id="b1",
    to_bed_id="b2",
    to_ward_type="icu",
    reason="step-up",
)
CANCELLED = AdmissionCancelled(
    occurred_at=datetime(2026, 3, 5, 10, tzinfo=UTC),
    actor="nurse",
    admission_id="adm-1",
    patient_id="p1",
    bed_id="b1",
    reason="entered in error",
)


def inbox(database: Database) -> set[str]:
    with database.session_factory() as session:
        return set(session.scalars(select(ProcessedEvent.event_id)))


def test_only_the_billing_queue_allows_a_single_active_consumer():
    assert topology.BILLING_QUEUE.arguments["x-single-active-consumer"] is True
    assert "x-single-active-consumer" not in topology.AUDIT_QUEUE.arguments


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


def test_a_discharge_after_a_dead_lettered_admission_is_dead_lettered_and_can_be_replayed(
    consumer,
):
    admission, discharge = event_codec.encode(ADMITTED), event_codec.encode(DISCHARGED)
    assert consumer.process(admission) is False  # no tariffs yet
    assert consumer.process(discharge) is False
    assert inbox(consumer.database) == set()  # so a replay is not taken for a duplicate
    assert state(consumer.database) == ([], 0, [])

    seed(consumer.database)
    assert consumer.process(admission) is True  # the dead letters, in their original order
    assert consumer.process(discharge) is True

    accounts, _, outbox = state(consumer.database)
    assert accounts == [("adm-1", AccountStatus.INVOICED, 25_000 + 2 * 40_000)]
    assert [key for key, _ in outbox] == ["billing.InvoiceIssued"]


@pytest.mark.parametrize("event", [TRANSFERRED, CANCELLED], ids=["transfer", "cancellation"])
def test_an_event_without_a_billing_account_is_dead_lettered(consumer, event, caplog):
    seed(consumer.database)

    with caplog.at_level("WARNING", logger="hms.shared.consumer"):
        assert consumer.process(event_codec.encode(event)) is False

    assert "attempt 3 of 3" in caplog.text and "NoBillingAccountError" in caplog.text
    assert inbox(consumer.database) == set()
    assert state(consumer.database) == ([], 0, [])


def test_a_duplicate_discharge_after_a_normal_stay_changes_nothing(consumer):
    seed(consumer.database)
    for event in (ADMITTED, DISCHARGED):
        assert consumer.process(event_codec.encode(event)) is True
    before = state(consumer.database)

    assert consumer.process(event_codec.encode(DISCHARGED)) is True

    assert state(consumer.database) == before


def moved(day: int, ward_type: str) -> PatientTransferred:
    return replace(
        TRANSFERRED,
        event_id=f"move-{day}",
        occurred_at=datetime(2026, 3, day, 10, tzinfo=UTC),
        to_ward_type=ward_type,
    )


@pytest.mark.parametrize("order", list(permutations((5, 6, 7))), ids=str)
def test_transfers_are_billed_by_when_they_happened_not_by_when_they_arrived(consumer, order):
    seed(consumer.database)
    moves = {5: moved(5, "icu"), 6: moved(6, "surgical"), 7: moved(7, "maternity")}
    discharged = replace(DISCHARGED, occurred_at=datetime(2026, 3, 8, 10, tzinfo=UTC))

    for event in (ADMITTED, *(moves[day] for day in order), discharged):
        assert consumer.process(event_codec.encode(event)) is True

    # One night in each ward: general, intensive care, surgical, maternity.
    total = 25_000 + 40_000 + 180_000 + 60_000 + 50_000
    accounts, _, _ = state(consumer.database)
    assert accounts == [("adm-1", AccountStatus.INVOICED, total)]


def test_a_transfer_stamped_before_its_admission_counts_from_the_admission(consumer):
    """Only a clock that was set back can cause this. It must not block the transfer."""
    seed(consumer.database)

    for event in (ADMITTED, moved(3, "icu"), DISCHARGED):
        assert consumer.process(event_codec.encode(event)) is True

    accounts, _, _ = state(consumer.database)
    assert accounts == [("adm-1", AccountStatus.INVOICED, 25_000 + 2 * 180_000)]


def test_an_event_already_in_the_inbox_is_a_duplicate_even_without_an_account(consumer):
    with consumer.database.session_factory.begin() as session:
        session.add(ProcessedEvent(event_id=DISCHARGED.event_id, event_name=DISCHARGED.name))

    assert consumer.process(event_codec.encode(DISCHARGED)) is True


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
