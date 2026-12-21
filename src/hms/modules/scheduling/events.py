"""Events published by the Scheduling module. These are its public contract."""

from dataclasses import dataclass
from datetime import datetime

from hms.shared import event_codec
from hms.shared.events import DomainEvent


@dataclass(frozen=True, kw_only=True)
class AppointmentBooked(DomainEvent):
    appointment_id: str
    patient_id: str
    practitioner_id: str
    start_at: datetime
    end_at: datetime

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class AppointmentCancelled(DomainEvent):
    appointment_id: str
    patient_id: str
    reason: str

    @property
    def subject_id(self) -> str:
        return self.patient_id


event_codec.register(
    AppointmentBooked,
    AppointmentCancelled,
)
