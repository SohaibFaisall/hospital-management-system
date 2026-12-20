"""Events published by the Admissions module. These are its public contract.

Billing (planned) will subscribe to PatientAdmitted and PatientDischarged.
"""

from dataclasses import dataclass

from hms.shared.events import DomainEvent


@dataclass(frozen=True, kw_only=True)
class PatientAdmitted(DomainEvent):
    admission_id: str
    patient_id: str
    ward_id: str
    bed_id: str
    attending_practitioner_id: str | None

    @property
    def subject_id(self) -> str:
        return self.patient_id


@dataclass(frozen=True, kw_only=True)
class PatientTransferred(DomainEvent):
    admission_id: str
    patient_id: str
    from_bed_id: str
    to_bed_id: str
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
class BedStatusChanged(DomainEvent):
    """Housekeeping changes (cleaning done, bed broken). Not about a patient."""

    bed_id: str
    from_status: str
    to_status: str
    reason: str | None
