from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from hms.modules.admissions.models import AdmissionStatus, BedStatus, Disposition, WardType
from hms.shared.time import UtcDatetime


class WardCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9\-]+$")
    name: str = Field(min_length=1, max_length=100)
    ward_type: WardType


class WardCensus(BaseModel):
    total: int
    available: int
    occupied: int
    cleaning: int
    out_of_service: int
    occupancy_rate: float = Field(description="Occupied beds / beds in service (0-1)")


class WardRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    code: str
    name: str
    ward_type: WardType


class WardWithCensus(WardRead):
    census: WardCensus


class BedCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=20)


class BedRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    ward_id: str
    label: str
    status: BedStatus


class BedStatusChange(BaseModel):
    """Housekeeping changes only. Occupancy changes through admit, transfer and discharge."""

    status: Literal[BedStatus.AVAILABLE, BedStatus.CLEANING, BedStatus.OUT_OF_SERVICE]
    reason: str | None = Field(default=None, max_length=500)


class AdmissionCreate(BaseModel):
    patient_id: str = Field(min_length=1, max_length=36)
    bed_id: str = Field(min_length=1, max_length=36)
    attending_practitioner_id: str | None = Field(default=None, max_length=36)
    reason: str = Field(min_length=1, max_length=500)
    emergency: bool = False


class TransferRequest(BaseModel):
    to_bed_id: str = Field(min_length=1, max_length=36)
    reason: str = Field(min_length=1, max_length=500)


class DischargeRequest(BaseModel):
    disposition: Disposition
    summary: str | None = Field(default=None, max_length=2000)


class CancelAdmissionRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500, description="Why it was entered in error")


class BedMovementRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    bed_id: str
    started_at: UtcDatetime
    ended_at: UtcDatetime | None


class AdmissionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    patient_id: str
    attending_practitioner_id: str | None
    current_bed_id: str
    status: AdmissionStatus
    reason: str
    emergency: bool
    admitted_at: UtcDatetime
    discharged_at: UtcDatetime | None
    disposition: Disposition | None
    discharge_summary: str | None
    cancelled_at: UtcDatetime | None
    cancellation_reason: str | None
    movements: list[BedMovementRead]
