"""The only questions other modules may ask synchronously (see ADR-0005), through the
`Directory` port."""

from sqlalchemy.orm import Session

from hms.modules.scheduling.models import Practitioner


def practitioner_exists(session: Session, practitioner_id: str) -> bool:
    return session.get(Practitioner, practitioner_id) is not None
