"""The only functions other modules may call synchronously (see ADR-0005).

In the microservices version each function becomes an HTTP call to the
Patients service, with the same signature.
"""

from sqlalchemy.orm import Session

from hms.modules.patients.models import Patient


def patient_exists(session: Session, patient_id: str) -> bool:
    """Internal existence check. Doesn't count as viewing the record, so it isn't audited."""
    return session.get(Patient, patient_id) is not None
