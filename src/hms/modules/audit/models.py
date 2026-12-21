from datetime import datetime

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from hms.shared.db import Base
from hms.shared.time import utcnow_naive


class AuditEntry(Base):
    """One append-only, hash-chained record of a domain event.

    Each entry's hash covers its contents plus the previous entry's hash, so
    editing or deleting any past entry breaks every hash after it.
    """

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(36), unique=True)
    event_name: Mapped[str] = mapped_column(String(100))
    actor: Mapped[str] = mapped_column(String(100))
    subject_id: Mapped[str | None] = mapped_column(String(36), index=True)
    occurred_at: Mapped[datetime]  # naive UTC
    # Server time when the entry was chained (naive UTC). In async audit mode this minus
    # occurred_at is the audit lag. Not covered by the hash: it is a measurement, not evidence.
    recorded_at: Mapped[datetime] = mapped_column(default=utcnow_naive)
    payload: Mapped[str] = mapped_column(Text)  # canonical JSON
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
