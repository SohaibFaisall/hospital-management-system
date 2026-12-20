"""The only functions other modules may call synchronously (see ADR-0005)."""

from sqlalchemy.orm import Session

from hms.modules.scheduling.models import Practitioner


def practitioner_exists(session: Session, practitioner_id: str) -> bool:
    return session.get(Practitioner, practitioner_id) is not None
