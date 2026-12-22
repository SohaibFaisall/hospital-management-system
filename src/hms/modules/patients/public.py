"""The only questions other modules may ask synchronously (see ADR-0005).

They ask through the `Directory` port: the monolith calls these functions, and between
services the question is an HTTP call to the Patients service's internal route.
"""

from sqlalchemy.orm import Session

from hms.modules.patients.models import Patient


def patient_exists(session: Session, patient_id: str) -> bool:
    """Internal existence check. Doesn't count as viewing the record, so it isn't audited."""
    return session.get(Patient, patient_id) is not None
