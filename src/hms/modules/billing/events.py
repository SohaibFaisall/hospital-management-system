"""Events published by Billing. Their subject is the patient, so they join the patient's trail."""

from dataclasses import dataclass

from hms.shared import event_codec
from hms.shared.events import DomainEvent


@dataclass(frozen=True, kw_only=True)
class InvoiceIssued(DomainEvent):
    account_id: str
    admission_id: str
    patient_id: str
    total_minor: int
    currency: str

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class PaymentRecorded(DomainEvent):
    account_id: str
    patient_id: str
    amount_minor: int
    method: str
    balance_minor: int

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class InvoicePaid(DomainEvent):
    account_id: str
    patient_id: str
    total_minor: int

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class BillingAccountVoided(DomainEvent):
    """Compensation: the admission was cancelled, so nothing is owed."""

    account_id: str
    admission_id: str
    patient_id: str
    reason: str

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class TariffChanged(DomainEvent):
    code: str
    old_price_minor: int
    new_price_minor: int


event_codec.register(
    InvoiceIssued,
    PaymentRecorded,
    InvoicePaid,
    BillingAccountVoided,
    TariffChanged,
)
