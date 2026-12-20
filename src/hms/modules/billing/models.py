from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from hms.shared.db import Base
from hms.shared.ids import new_id
from hms.shared.time import utcnow_naive


class AccountStatus(StrEnum):
    OPEN = "open"  # stay in progress, charges accruing
    INVOICED = "invoiced"  # discharged, invoice issued, awaiting payment
    PAID = "paid"
    VOID = "void"  # admission cancelled: compensation, nothing owed


class PaymentMethod(StrEnum):
    CASH = "cash"
    CARD = "card"
    BANK_TRANSFER = "bank_transfer"
    INSURANCE = "insurance"


def _in(values: type[StrEnum]) -> str:
    return ", ".join(f"'{v.value}'" for v in values)


class Tariff(Base):
    """Price list. Charge lines copy the price, so later changes never alter old invoices."""

    __tablename__ = "tariffs"
    __table_args__ = (CheckConstraint("unit_price_minor >= 0", name="ck_tariffs_price"),)

    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    description: Mapped[str] = mapped_column(String(200))
    unit_price_minor: Mapped[int]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow_naive, onupdate=utcnow_naive)


class BillingAccount(Base):
    """One account per admission. Amounts are integers in minor units (pence)."""

    __tablename__ = "billing_accounts"
    __table_args__ = (
        CheckConstraint(f"status IN ({_in(AccountStatus)})", name="ck_billing_accounts_status"),
        CheckConstraint(
            "total_minor >= 0 AND paid_minor >= 0 AND paid_minor <= total_minor",
            name="ck_billing_accounts_amounts",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    # Plain IDs: admissions and patients belong to other modules (ADR-0005).
    admission_id: Mapped[str] = mapped_column(String(36), unique=True)
    patient_id: Mapped[str] = mapped_column(String(36), index=True)
    status: Mapped[str] = mapped_column(String(20), default=AccountStatus.OPEN)
    currency: Mapped[str] = mapped_column(String(3))
    total_minor: Mapped[int] = mapped_column(default=0)
    paid_minor: Mapped[int] = mapped_column(default=0)
    opened_at: Mapped[datetime] = mapped_column(default=utcnow_naive)
    invoiced_at: Mapped[datetime | None]
    voided_at: Mapped[datetime | None]
    void_reason: Mapped[str | None] = mapped_column(String(500))

    lines: Mapped[list["ChargeLine"]] = relationship(
        order_by="ChargeLine.created_at", lazy="selectin"
    )
    payments: Mapped[list["Payment"]] = relationship(
        order_by="Payment.received_at", lazy="selectin"
    )

    @property
    def balance_minor(self) -> int:
        return self.total_minor - self.paid_minor


class StaySegment(Base):
    """Billing's own record of which ward type the patient was in, built from events."""

    __tablename__ = "billing_stay_segments"
    __table_args__ = (
        Index(
            "uq_billing_segments_one_open_per_account",
            "account_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
            sqlite_where=text("ended_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey("billing_accounts.id"), index=True)
    ward_type: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]


class ChargeLine(Base):
    __tablename__ = "billing_charge_lines"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_charge_lines_quantity"),
        CheckConstraint(
            "amount_minor = quantity * unit_price_minor", name="ck_charge_lines_arithmetic"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey("billing_accounts.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int]
    unit_price_minor: Mapped[int]
    amount_minor: Mapped[int]
    service_date: Mapped[date]
    created_at: Mapped[datetime] = mapped_column(default=utcnow_naive)


class Payment(Base):
    __tablename__ = "billing_payments"
    __table_args__ = (
        CheckConstraint("amount_minor > 0", name="ck_payments_amount"),
        CheckConstraint(f"method IN ({_in(PaymentMethod)})", name="ck_payments_method"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey("billing_accounts.id"), index=True)
    amount_minor: Mapped[int]
    method: Mapped[str] = mapped_column(String(20))
    reference: Mapped[str | None] = mapped_column(String(100))
    received_by: Mapped[str] = mapped_column(String(100))
    received_at: Mapped[datetime] = mapped_column(default=utcnow_naive)


class ProcessedEvent(Base):
    """Inbox: events billing has already handled, so a redelivered event is a no-op."""

    __tablename__ = "billing_processed_events"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_name: Mapped[str] = mapped_column(String(100))
    processed_at: Mapped[datetime] = mapped_column(default=utcnow_naive)
