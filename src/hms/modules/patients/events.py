"""Events published by the Patients module. These are its public contract."""

from dataclasses import dataclass

from hms.shared import event_codec
from hms.shared.events import DomainEvent


@dataclass(frozen=True, kw_only=True)
class PatientRegistered(DomainEvent):
    patient_id: str
    mrn: str

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class PatientRecordViewed(DomainEvent):
    """Published on every read of a full patient record, as access-logging rules require."""

    patient_id: str
    view: str = "summary"

    @property
    def subject_id(self) -> str:
        return self.patient_id


event_codec.register(
    PatientRegistered,
    PatientRecordViewed,
)
