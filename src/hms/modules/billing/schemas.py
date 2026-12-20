from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from hms.modules.billing.models import AccountStatus, PaymentMethod
from hms.shared.time import UtcDatetime


class ChargeLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    description: str
    quantity: int
    unit_price_minor: int
    amount_minor: int
    service_date: date


class PaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    amount_minor: int
    method: PaymentMethod
    reference: str | None
    received_by: str
    received_at: UtcDatetime


class AccountSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    admission_id: str
    patient_id: str
    status: AccountStatus
    currency: str
    total_minor: int = Field(description="Amounts are in minor units, e.g. pence")
    paid_minor: int
    balance_minor: int
    opened_at: UtcDatetime
    invoiced_at: UtcDatetime | None
    voided_at: UtcDatetime | None
    void_reason: str | None


class AccountRead(AccountSummary):
    lines: list[ChargeLineRead]
    payments: list[PaymentRead]


class PaymentCreate(BaseModel):
    amount_minor: int = Field(gt=0, le=100_000_000, description="In minor units, e.g. pence")
    method: PaymentMethod
    reference: str | None = Field(default=None, max_length=100)


class TariffRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    description: str
    unit_price_minor: int
    updated_at: UtcDatetime


class TariffUpdate(BaseModel):
    unit_price_minor: int = Field(ge=0, le=100_000_000)
