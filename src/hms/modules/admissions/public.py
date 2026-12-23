"""The only questions other modules may ask synchronously (see ADR-0005), through the
`Directory` port."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from hms.modules.admissions.models import Admission, AdmissionStatus


def patient_is_admitted(session: Session, patient_id: str) -> bool:
    statement = select(Admission.id).where(
        Admission.patient_id == patient_id, Admission.status == AdmissionStatus.ADMITTED
    )
    return session.scalars(statement).first() is not None
