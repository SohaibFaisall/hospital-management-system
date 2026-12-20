from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from hms.shared.db import Base
from hms.shared.ids import new_id
from hms.shared.time import utcnow_naive


class AppointmentStatus(StrEnum):
    BOOKED = "booked"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class Practitioner(Base):
    __tablename__ = "practitioners"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    full_name: Mapped[str] = mapped_column(String(200))
    specialty: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(default=utcnow_naive)


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        Index("ix_appointments_practitioner_start", "practitioner_id", "start_at"),
        Index("ix_appointments_patient_start", "patient_id", "start_at"),
        CheckConstraint("end_at > start_at", name="ck_appointments_time_order"),
        CheckConstraint(
            "status IN ('booked', 'cancelled', 'completed')", name="ck_appointments_status"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    # Plain ID, no foreign key: patients belong to another module (ADR-0005).
    patient_id: Mapped[str] = mapped_column(String(36))
    practitioner_id: Mapped[str] = mapped_column(ForeignKey("practitioners.id"))
    start_at: Mapped[datetime]  # naive UTC
    end_at: Mapped[datetime]  # naive UTC, exclusive
    status: Mapped[str] = mapped_column(String(20), default=AppointmentStatus.BOOKED)
    reason: Mapped[str | None] = mapped_column(String(500))
    cancellation_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(default=utcnow_naive)
