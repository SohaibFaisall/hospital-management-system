"""Events published by the Admissions module. These are its public contract.

Billing subscribes to the admission lifecycle events to run its saga (ADR-0009).
"""

from dataclasses import dataclass

from hms.shared import event_codec
from hms.shared.events import DomainEvent


@dataclass(frozen=True, kw_only=True)
class PatientAdmitted(DomainEvent):
    admission_id: str
    patient_id: str
    ward_id: str
    ward_type: str  # carried so consumers (billing) needn't query Admissions
    bed_id: str
    attending_practitioner_id: str | None
    emergency: bool = False  # events stored before this field have none

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class PatientTransferred(DomainEvent):
    admission_id: str
    patient_id: str
    from_bed_id: str
    to_bed_id: str
    to_ward_type: str
    reason: str

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class PatientDischarged(DomainEvent):
    admission_id: str
    patient_id: str
    bed_id: str
    disposition: str

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class AdmissionCancelled(DomainEvent):
    """The admission was entered in error. Consumers must undo what it caused."""

    admission_id: str
    patient_id: str
    bed_id: str
    reason: str

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class BedStatusChanged(DomainEvent):
    """Housekeeping changes (cleaning done, bed broken). Not about a patient."""

    bed_id: str
    from_status: str
    to_status: str
    reason: str | None


event_codec.register(
    PatientAdmitted,
    PatientTransferred,
    PatientDischarged,
    AdmissionCancelled,
    BedStatusChanged,
)
