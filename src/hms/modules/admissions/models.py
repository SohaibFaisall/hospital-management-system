from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, false, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from hms.shared.db import Base
from hms.shared.ids import new_id
from hms.shared.time import utcnow_naive


class WardType(StrEnum):
    GENERAL = "general"
    ICU = "icu"
    MATERNITY = "maternity"
    PEDIATRIC = "pediatric"
    SURGICAL = "surgical"


class BedStatus(StrEnum):
    AVAILABLE = "available"
    OCCUPIED = "occupied"
    CLEANING = "cleaning"
    OUT_OF_SERVICE = "out_of_service"


class AdmissionStatus(StrEnum):
    ADMITTED = "admitted"
    DISCHARGED = "discharged"
    CANCELLED = "cancelled"  # entered in error: the stay is voided, not completed


class Disposition(StrEnum):
    """Where the patient went on discharge (simplified HL7 discharge disposition)."""

    HOME = "home"
    TRANSFERRED_OUT = "transferred_out"
    AGAINST_MEDICAL_ADVICE = "against_medical_advice"
    DECEASED = "deceased"


def _in(values: type[StrEnum]) -> str:
    return ", ".join(f"'{v.value}'" for v in values)


class Ward(Base):
    __tablename__ = "wards"
    __table_args__ = (CheckConstraint(f"ward_type IN ({_in(WardType)})", name="ck_wards_type"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    ward_type: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(default=utcnow_naive)


class Bed(Base):
    __tablename__ = "beds"
    __table_args__ = (
        UniqueConstraint("ward_id", "label", name="uq_beds_ward_label"),
        CheckConstraint(f"status IN ({_in(BedStatus)})", name="ck_beds_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    ward_id: Mapped[str] = mapped_column(ForeignKey("wards.id"), index=True)
    label: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=BedStatus.AVAILABLE)
    created_at: Mapped[datetime] = mapped_column(default=utcnow_naive)


ACTIVE = text("status = 'admitted'")


class Admission(Base):
    """An inpatient stay. `current_bed_id` moves on transfer; history is in BedAssignment."""

    __tablename__ = "admissions"
    __table_args__ = (
        # The database itself guarantees the two core invariants, even under concurrency:
        # a patient has at most one active admission...
        Index(
            "uq_admissions_one_active_per_patient",
            "patient_id",
            unique=True,
            postgresql_where=ACTIVE,
            sqlite_where=ACTIVE,
        ),
        # ...and a bed holds at most one admitted patient.
        Index(
            "uq_admissions_one_patient_per_bed",
            "current_bed_id",
            unique=True,
            postgresql_where=ACTIVE,
            sqlite_where=ACTIVE,
        ),
        CheckConstraint(f"status IN ({_in(AdmissionStatus)})", name="ck_admissions_status"),
        CheckConstraint(
            f"disposition IS NULL OR disposition IN ({_in(Disposition)})",
            name="ck_admissions_disposition",
        ),
        # Discharge or cancellation details are present exactly when the stay has ended that way.
        CheckConstraint(
            "(status = 'admitted' AND discharged_at IS NULL AND disposition IS NULL"
            " AND cancelled_at IS NULL)"
            " OR (status = 'discharged' AND discharged_at IS NOT NULL AND disposition IS NOT NULL"
            " AND cancelled_at IS NULL)"
            " OR (status = 'cancelled' AND cancelled_at IS NOT NULL"
            " AND cancellation_reason IS NOT NULL"
            " AND discharged_at IS NULL AND disposition IS NULL)",
            name="ck_admissions_discharge_consistency",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    # Plain IDs: patients and practitioners belong to other modules (ADR-0005).
    patient_id: Mapped[str] = mapped_column(String(36), index=True)
    attending_practitioner_id: Mapped[str | None] = mapped_column(String(36))
    current_bed_id: Mapped[str] = mapped_column(ForeignKey("beds.id"))
    status: Mapped[str] = mapped_column(String(20), default=AdmissionStatus.ADMITTED)
    reason: Mapped[str] = mapped_column(String(500))
    # The database has the default too, for a process that does not know the column yet.
    emergency: Mapped[bool] = mapped_column(default=False, server_default=false())
    admitted_at: Mapped[datetime] = mapped_column(default=utcnow_naive)
    discharged_at: Mapped[datetime | None]
    disposition: Mapped[str | None] = mapped_column(String(30))
    discharge_summary: Mapped[str | None] = mapped_column(String(2000))
    cancelled_at: Mapped[datetime | None]
    cancellation_reason: Mapped[str | None] = mapped_column(String(500))

    movements: Mapped[list["BedAssignment"]] = relationship(
        order_by="BedAssignment.started_at", lazy="selectin"
    )


class BedAssignment(Base):
    """Which bed the patient was in, and when. One row per stay in a bed."""

    __tablename__ = "bed_assignments"
    __table_args__ = (
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at", name="ck_bed_assignments_order"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    admission_id: Mapped[str] = mapped_column(ForeignKey("admissions.id"), index=True)
    bed_id: Mapped[str] = mapped_column(ForeignKey("beds.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(default=utcnow_naive)
    ended_at: Mapped[datetime | None]
