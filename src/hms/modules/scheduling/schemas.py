from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from hms.modules.scheduling.models import AppointmentStatus
from hms.shared.time import UtcDatetime


class PractitionerCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    full_name: str = Field(min_length=1, max_length=200)
    specialty: str = Field(min_length=1, max_length=100)


class PractitionerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    full_name: str
    specialty: str


class AppointmentCreate(BaseModel):
    patient_id: str = Field(min_length=1, max_length=36)
    practitioner_id: str = Field(min_length=1, max_length=36)
    start_at: AwareDatetime = Field(
        description="Must include a UTC offset, e.g. 2027-01-05T09:00:00+05:00"
    )
    duration_minutes: int = Field(default=15, ge=5, le=240)
    reason: str | None = Field(default=None, max_length=500)


class AppointmentCancel(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class AppointmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    patient_id: str
    practitioner_id: str
    start_at: UtcDatetime
    end_at: UtcDatetime
    status: AppointmentStatus
    reason: str | None
    cancellation_reason: str | None
