from datetime import date, datetime

from sqlalchemy import CheckConstraint, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from hms.shared.db import Base
from hms.shared.ids import new_id, new_mrn
from hms.shared.time import utcnow_naive


class Patient(Base):
    __tablename__ = "patients"
    __table_args__ = (
        # Supports duplicate detection and name search.
        Index("ix_patients_identity", "family_name", "given_name", "birth_date"),
        CheckConstraint(
            "gender IN ('male', 'female', 'other', 'unknown')", name="ck_patients_gender"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    mrn: Mapped[str] = mapped_column(String(20), unique=True, default=new_mrn)
    given_name: Mapped[str] = mapped_column(String(100))
    family_name: Mapped[str] = mapped_column(String(100))
    birth_date: Mapped[date]
    gender: Mapped[str] = mapped_column(String(10))
    phone: Mapped[str | None] = mapped_column(String(20))
    emergency_contact_name: Mapped[str | None] = mapped_column(String(100))
    emergency_contact_phone: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(default=utcnow_naive)
