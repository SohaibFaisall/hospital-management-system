"""Billing: a choreographed saga driven by admission events.

    PatientAdmitted      -> open account, start a stay segment, charge the admission fee
    PatientTransferred   -> split the segment at the time of the move: new ward type from then
    PatientDischarged    -> close the segment, charge bed days (midnight census), issue invoice
    AdmissionCancelled   -> compensate: void the account, nothing is owed
    (payments via API)   -> when the balance reaches zero, the invoice is paid

In this monolith the handlers run inside the admission's own transaction (ADR-0003),
so billing and admissions can never disagree. The price: a billing failure, such as a
missing tariff, blocks the clinical action. Phase 2 moves billing behind a broker, which
removes that coupling but makes billing eventually consistent (ADR-0009).

Every handler is idempotent (an inbox of processed event IDs), because a message broker
may deliver the same event twice.
"""

import logging
from collections.abc import Callable
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from hms.modules.admissions.events import (
    AdmissionCancelled,
    PatientAdmitted,
    PatientDischarged,
    PatientTransferred,
)
from hms.modules.billing.census import Segment, count_bed_days
from hms.modules.billing.events import (
    BillingAccountVoided,
    InvoiceIssued,
    InvoicePaid,
    PaymentRecorded,
    TariffChanged,
)
from hms.modules.billing.models import (
    AccountStatus,
    BillingAccount,
    ChargeLine,
    Payment,
    ProcessedEvent,
    StaySegment,
    Tariff,
)
from hms.modules.billing.schemas import PaymentCreate, TariffUpdate
from hms.shared.errors import BusinessRuleError, NotFoundError
from hms.shared.events import DomainEvent, EventBus
from hms.shared.time import as_utc, to_utc_naive

logger = logging.getLogger(__name__)

ADMISSION_FEE = "ADMISSION"
EMERGENCY_FEE = "EMERGENCY"

# Synthetic prices in pence. The migration seeds the same list into real databases.
DEFAULT_TARIFFS: dict[str, tuple[str, int]] = {
    ADMISSION_FEE: ("Admission fee", 25_000),
    EMERGENCY_FEE: ("Emergency admission fee", 15_000),
    "BED_DAY_GENERAL": ("Bed day, general ward", 40_000),
    "BED_DAY_ICU": ("Bed day, intensive care", 180_000),
    "BED_DAY_MATERNITY": ("Bed day, maternity", 50_000),
    "BED_DAY_PEDIATRIC": ("Bed day, paediatrics", 45_000),
    "BED_DAY_SURGICAL": ("Bed day, surgical ward", 60_000),
}


def bed_day_code(ward_type: str) -> str:
    return f"BED_DAY_{ward_type.upper()}"


def seed_default_tariffs(session: Session) -> None:
    """Insert or reset the default price list (test databases and demos)."""
    for code, (description, price) in DEFAULT_TARIFFS.items():
        tariff = session.get(Tariff, code)
        if tariff is None:
            session.add(Tariff(code=code, description=description, unit_price_minor=price))
        else:
            tariff.description, tariff.unit_price_minor = description, price
    session.flush()


# --- Saga steps (event handlers) ----------------------------------------------


class BillingSaga:
    def __init__(self, bus: EventBus, currency: str, timezone: ZoneInfo) -> None:
        self.bus = bus
        self.currency = currency
        self.timezone = timezone

    def register(self) -> None:
        handlers: dict[type[DomainEvent], Callable] = {
            PatientAdmitted: self.on_admitted,
            PatientTransferred: self.on_transferred,
            PatientDischarged: self.on_discharged,
            AdmissionCancelled: self.on_cancelled,
        }
        for event_type, handler in handlers.items():
            self.bus.subscribe(event_type, _once(handler))

    def on_admitted(self, event: PatientAdmitted, session: Session) -> None:
        # Fail fast: if this ward type can't be billed, refuse now, not at discharge.
        _tariff(session, bed_day_code(event.ward_type))
        fees = [_tariff(session, ADMISSION_FEE)]
        if event.emergency:
            fees.append(_tariff(session, EMERGENCY_FEE))
        at = to_utc_naive(event.occurred_at)

        account = BillingAccount(
            admission_id=event.admission_id,
            patient_id=event.patient_id,
            currency=self.currency,
            opened_at=at,
        )
        session.add(account)
        session.flush()
        session.add(StaySegment(account_id=account.id, ward_type=event.ward_type, started_at=at))
        for fee in fees:
            _add_line(session, account, fee, quantity=1, service_date=self._local_date(at))

    def on_transferred(self, event: PatientTransferred, session: Session) -> None:
        _tariff(session, bed_day_code(event.to_ward_type))
        account = _lock_account(session, event.admission_id)
        if account is None:
            return
        # Placed by when it happened: a transfer that arrives late, after a newer one, splits
        # the segment it belongs to and leaves the newer one as it is.
        segment, at = _segment_at(session, account, to_utc_naive(event.occurred_at))
        moved = StaySegment(
            account_id=account.id,
            ward_type=event.to_ward_type,
            started_at=at,
            ended_at=segment.ended_at,  # None for the current segment
        )
        segment.ended_at = at
        session.flush()  # the closed segment must leave the "one open" index first
        session.add(moved)

    def on_discharged(self, event: PatientDischarged, session: Session) -> None:
        account = _lock_account(session, event.admission_id)
        if account is None:
            return
        at = to_utc_naive(event.occurred_at)
        _open_segment(session, account).ended_at = at
        session.flush()

        segments = [
            Segment(s.ward_type, as_utc(s.started_at), as_utc(s.ended_at))
            for s in session.scalars(
                select(StaySegment).where(StaySegment.account_id == account.id)
            )
            if s.ended_at is not None
        ]
        for ward_type, days in sorted(count_bed_days(segments, self.timezone).items()):
            tariff = _tariff(session, bed_day_code(ward_type))
            _add_line(session, account, tariff, quantity=days, service_date=self._local_date(at))

        account.status = AccountStatus.INVOICED
        account.invoiced_at = at
        session.flush()
        self.bus.publish(
            InvoiceIssued(
                actor=event.actor,
                account_id=account.id,
                admission_id=account.admission_id,
                patient_id=account.patient_id,
                total_minor=account.total_minor,
                currency=account.currency,
            ),
            session,
        )

    def on_cancelled(self, event: AdmissionCancelled, session: Session) -> None:
        """Compensating action: the stay was entered in error, so nothing is owed."""
        account = _lock_account(session, event.admission_id)
        if account is None:
            return
        at = to_utc_naive(event.occurred_at)
        segment = _open_segment(session, account, required=False)
        if segment is not None:
            segment.ended_at = at
        account.status = AccountStatus.VOID
        account.total_minor = 0  # lines stay as a record of what was voided
        account.voided_at = at
        account.void_reason = event.reason
        session.flush()
        self.bus.publish(
            BillingAccountVoided(
                actor=event.actor,
                account_id=account.id,
                admission_id=account.admission_id,
                patient_id=account.patient_id,
                reason=event.reason,
            ),
            session,
        )

    def _local_date(self, utc_naive: datetime) -> date:
        return as_utc(utc_naive).astimezone(self.timezone).date()


def _once(handler: Callable[[DomainEvent, Session], None]) -> Callable:
    """Idempotent consumer: record the event ID in the same transaction as its effects."""

    def run(event: DomainEvent, session: Session) -> None:
        if session.get(ProcessedEvent, event.event_id) is not None:
            logger.info("Billing skipped duplicate event %s", event.event_id)
            return
        session.add(ProcessedEvent(event_id=event.event_id, event_name=event.name))
        handler(event, session)

    return run


# --- API operations -----------------------------------------------------------


class BillingService:
    def __init__(self, session: Session, bus: EventBus, actor: str) -> None:
        self.session = session
        self.bus = bus
        self.actor = actor

    def get_account(self, account_id: str) -> BillingAccount:
        account = self.session.get(BillingAccount, account_id)
        if account is None:
            raise NotFoundError(f"Billing account {account_id} not found")
        return account

    def list_accounts(
        self, status: AccountStatus | None, patient_id: str | None, limit: int
    ) -> list[BillingAccount]:
        statement = select(BillingAccount).order_by(BillingAccount.opened_at.desc()).limit(limit)
        if status is not None:
            statement = statement.where(BillingAccount.status == status)
        if patient_id is not None:
            statement = statement.where(BillingAccount.patient_id == patient_id)
        return list(self.session.scalars(statement))

    def record_payment(self, account_id: str, data: PaymentCreate) -> BillingAccount:
        # Locked: two cashiers taking payment at once must not overpay the invoice.
        account = self.session.scalars(
            select(BillingAccount)
            .where(BillingAccount.id == account_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        if account is None:
            raise NotFoundError(f"Billing account {account_id} not found")
        if account.status != AccountStatus.INVOICED:
            raise BusinessRuleError(
                f"Payments are taken on invoiced accounts, not {account.status}"
            )
        if data.amount_minor > account.balance_minor:
            raise BusinessRuleError(
                f"Payment of {data.amount_minor} exceeds the balance of {account.balance_minor}"
            )

        self.session.add(
            Payment(
                account_id=account.id,
                amount_minor=data.amount_minor,
                method=data.method,
                reference=data.reference,
                received_by=self.actor,
            )
        )
        # Increment in SQL, not Python: even without the row lock, concurrent payments
        # can't silently overwrite each other, and the paid <= total CHECK still applies.
        account.paid_minor = BillingAccount.paid_minor + data.amount_minor
        self.session.flush()
        self.session.refresh(account, attribute_names=["paid_minor"])
        self.bus.publish(
            PaymentRecorded(
                actor=self.actor,
                account_id=account.id,
                patient_id=account.patient_id,
                amount_minor=data.amount_minor,
                method=data.method,
                balance_minor=account.balance_minor,
            ),
            self.session,
        )
        if account.balance_minor == 0:
            account.status = AccountStatus.PAID
            self.bus.publish(
                InvoicePaid(
                    actor=self.actor,
                    account_id=account.id,
                    patient_id=account.patient_id,
                    total_minor=account.total_minor,
                ),
                self.session,
            )
        self.session.flush()
        self.session.refresh(account, attribute_names=["payments"])
        return account

    def list_tariffs(self) -> list[Tariff]:
        return list(self.session.scalars(select(Tariff).order_by(Tariff.code)))

    def update_tariff(self, code: str, data: TariffUpdate) -> Tariff:
        tariff = _tariff(self.session, code, lock=True)
        old_price = tariff.unit_price_minor
        tariff.unit_price_minor = data.unit_price_minor
        self.session.flush()
        self.bus.publish(
            TariffChanged(
                actor=self.actor,
                code=code,
                old_price_minor=old_price,
                new_price_minor=data.unit_price_minor,
            ),
            self.session,
        )
        return tariff


# --- Helpers ------------------------------------------------------------------


def _tariff(session: Session, code: str, lock: bool = False) -> Tariff:
    statement = select(Tariff).where(Tariff.code == code)
    if lock:
        statement = statement.with_for_update()
    tariff = session.scalars(statement).one_or_none()
    if tariff is None:
        raise BusinessRuleError(f"No billing tariff {code}: ask an administrator to add it")
    return tariff


def _lock_account(session: Session, admission_id: str) -> BillingAccount | None:
    account = session.scalars(
        select(BillingAccount)
        .where(BillingAccount.admission_id == admission_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if account is None:
        # Admissions made before billing existed have no account: they stay unbilled.
        logger.warning("No billing account for admission %s; skipping", admission_id)
        return None
    if account.status != AccountStatus.OPEN:
        raise BusinessRuleError(f"Billing account is already {account.status}")
    return account


def _open_segment(
    session: Session, account: BillingAccount, required: bool = True
) -> StaySegment | None:
    segment = session.scalars(
        select(StaySegment).where(
            StaySegment.account_id == account.id, StaySegment.ended_at.is_(None)
        )
    ).one_or_none()
    if segment is None and required:
        raise BusinessRuleError("Billing has no open stay segment for this admission")
    return segment


def _segment_at(
    session: Session, account: BillingAccount, at: datetime
) -> tuple[StaySegment, datetime]:
    """The segment of an open stay that covers `at`, and the time to split it.

    The segments have no gaps, and the last one is open. A time before the admission can only
    come from a clock that was set back, so it counts as the time of admission.
    """
    segments = session.scalars(
        select(StaySegment).where(StaySegment.account_id == account.id)
    ).all()
    if all(s.ended_at is not None for s in segments):
        raise BusinessRuleError("Billing has no open stay segment for this admission")
    at = max(at, min(s.started_at for s in segments))
    covering = (
        s for s in segments if s.started_at <= at and (s.ended_at is None or at < s.ended_at)
    )
    return next(covering), at


def _add_line(
    session: Session, account: BillingAccount, tariff: Tariff, quantity: int, service_date: date
) -> None:
    amount = quantity * tariff.unit_price_minor
    session.add(
        ChargeLine(
            account_id=account.id,
            code=tariff.code,
            description=tariff.description,
            quantity=quantity,
            unit_price_minor=tariff.unit_price_minor,
            amount_minor=amount,
            service_date=service_date,
        )
    )
    account.total_minor += amount
    session.flush()
