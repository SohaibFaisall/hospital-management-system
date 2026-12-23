"""Admissions & beds: admit, transfer and discharge patients, and track bed status.

Bed state machine
-----------------
    available --admit/transfer in--> occupied --discharge/transfer out--> cleaning
    cleaning --housekeeping--> available
    available | cleaning --housekeeping--> out_of_service --housekeeping--> available

Concurrency
-----------
Every operation locks the rows it changes with SELECT ... FOR UPDATE. When an operation
needs two beds (a transfer), it locks them in ID order, so two crossing transfers can
never deadlock. Partial unique indexes back up the two core invariants in the database
(see models.py). If two requests still race past the checks, the loser gets a 409.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hms.modules.admissions.events import (
    AdmissionCancelled,
    BedStatusChanged,
    PatientAdmitted,
    PatientDischarged,
    PatientTransferred,
)
from hms.modules.admissions.models import (
    Admission,
    AdmissionStatus,
    Bed,
    BedAssignment,
    BedStatus,
    Ward,
)
from hms.modules.admissions.schemas import (
    AdmissionCreate,
    BedCreate,
    BedStatusChange,
    CancelAdmissionRequest,
    DischargeRequest,
    TransferRequest,
    WardCensus,
    WardCreate,
)
from hms.shared.directory import Directory
from hms.shared.errors import BusinessRuleError, ConflictError, NotFoundError
from hms.shared.events import EventBus
from hms.shared.time import utcnow_naive

# An admission "entered in error" may be cancelled only this soon after it was made.
# Later corrections are clinical events (discharge), not deletions of history.
CANCELLATION_WINDOW = timedelta(hours=24)

# Manual (housekeeping) bed transitions. Occupancy changes only through admissions.
HOUSEKEEPING_TRANSITIONS: set[tuple[BedStatus, BedStatus]] = {
    (BedStatus.CLEANING, BedStatus.AVAILABLE),
    (BedStatus.CLEANING, BedStatus.OUT_OF_SERVICE),
    (BedStatus.AVAILABLE, BedStatus.OUT_OF_SERVICE),
    (BedStatus.AVAILABLE, BedStatus.CLEANING),
    (BedStatus.OUT_OF_SERVICE, BedStatus.AVAILABLE),
}

# Maps a unique-index violation to a readable message (PostgreSQL names the index,
# SQLite names the column).
_UNIQUE_VIOLATIONS = {
    "uq_admissions_one_active_per_patient": "Patient is already admitted",
    "admissions.patient_id": "Patient is already admitted",
    "uq_admissions_one_patient_per_bed": "Bed is already occupied",
    "admissions.current_bed_id": "Bed is already occupied",
}


class AdmissionsService:
    def __init__(self, session: Session, bus: EventBus, actor: str, directory: Directory) -> None:
        self.session = session
        self.bus = bus
        self.actor = actor
        self.directory = directory

    # --- Wards and beds ------------------------------------------------------

    def create_ward(self, data: WardCreate) -> Ward:
        code = data.code.upper()
        if self.session.scalars(select(Ward.id).where(Ward.code == code)).first():
            raise ConflictError(f"Ward code {code} already exists")
        ward = Ward(code=code, name=data.name, ward_type=data.ward_type)
        self.session.add(ward)
        self.session.flush()
        return ward

    def list_wards_with_census(self) -> list[tuple[Ward, WardCensus]]:
        counts: dict[str, dict[str, int]] = {}
        rows = self.session.execute(
            select(Bed.ward_id, Bed.status, func.count()).group_by(Bed.ward_id, Bed.status)
        )
        for ward_id, status, count in rows:
            counts.setdefault(ward_id, {})[status] = count
        wards = self.session.scalars(select(Ward).order_by(Ward.code))
        return [(ward, _census(counts.get(ward.id, {}))) for ward in wards]

    def add_bed(self, ward_id: str, data: BedCreate) -> Bed:
        if self.session.get(Ward, ward_id) is None:
            raise NotFoundError(f"Ward {ward_id} not found")
        label = data.label.upper()
        duplicate = select(Bed.id).where(Bed.ward_id == ward_id, Bed.label == label)
        if self.session.scalars(duplicate).first():
            raise ConflictError(f"Bed {label} already exists in this ward")
        bed = Bed(ward_id=ward_id, label=label)
        self.session.add(bed)
        self.session.flush()
        return bed

    def list_beds(self, ward_id: str, status: BedStatus | None = None) -> list[Bed]:
        if self.session.get(Ward, ward_id) is None:
            raise NotFoundError(f"Ward {ward_id} not found")
        statement = select(Bed).where(Bed.ward_id == ward_id).order_by(Bed.label)
        if status is not None:
            statement = statement.where(Bed.status == status)
        return list(self.session.scalars(statement))

    def change_bed_status(self, bed_id: str, data: BedStatusChange) -> Bed:
        bed = self._lock_beds([bed_id])[bed_id]
        current, target = BedStatus(bed.status), BedStatus(data.status)
        if current == BedStatus.OCCUPIED:
            raise BusinessRuleError(
                "An occupied bed changes status only through a transfer or discharge"
            )
        if (current, target) not in HOUSEKEEPING_TRANSITIONS:
            raise BusinessRuleError(f"Cannot change a bed from {current} to {target}")

        bed.status = target
        self.bus.publish(
            BedStatusChanged(
                actor=self.actor,
                bed_id=bed.id,
                from_status=current,
                to_status=target,
                reason=data.reason,
            ),
            self.session,
        )
        return bed

    # --- Admissions ----------------------------------------------------------

    def admit(self, data: AdmissionCreate) -> Admission:
        # Ask before locking the bed: the answer may come from another service.
        if not self.directory.patient_exists(self.session, data.patient_id):
            raise NotFoundError(f"Patient {data.patient_id} not found")
        if data.attending_practitioner_id and not self.directory.practitioner_exists(
            self.session, data.attending_practitioner_id
        ):
            raise NotFoundError(f"Practitioner {data.attending_practitioner_id} not found")

        bed = self._lock_beds([data.bed_id])[data.bed_id]
        self._require_available(bed)
        if self._active_admission_id(data.patient_id) is not None:
            raise ConflictError("Patient is already admitted")

        admission = Admission(
            patient_id=data.patient_id,
            attending_practitioner_id=data.attending_practitioner_id,
            current_bed_id=bed.id,
            reason=data.reason,
            emergency=data.emergency,
        )
        self.session.add(admission)
        self._flush_or_conflict()  # assigns admission.id
        self.session.add(BedAssignment(admission_id=admission.id, bed_id=bed.id))
        bed.status = BedStatus.OCCUPIED
        self._flush_or_conflict()

        self.bus.publish(
            PatientAdmitted(
                actor=self.actor,
                admission_id=admission.id,
                patient_id=admission.patient_id,
                ward_id=bed.ward_id,
                ward_type=self._ward_type(bed),
                bed_id=bed.id,
                attending_practitioner_id=admission.attending_practitioner_id,
                emergency=admission.emergency,
            ),
            self.session,
        )
        return self._reload(admission)

    def transfer(self, admission_id: str, data: TransferRequest) -> Admission:
        admission = self._lock_active_admission(admission_id)
        from_bed_id = admission.current_bed_id
        if data.to_bed_id == from_bed_id:
            raise BusinessRuleError("Patient is already in that bed")

        beds = self._lock_beds([from_bed_id, data.to_bed_id])
        target = beds[data.to_bed_id]
        self._require_available(target)

        now = utcnow_naive()
        self._close_current_assignment(admission, now)
        self.session.add(BedAssignment(admission_id=admission.id, bed_id=target.id, started_at=now))
        beds[from_bed_id].status = BedStatus.CLEANING
        target.status = BedStatus.OCCUPIED
        admission.current_bed_id = target.id
        self._flush_or_conflict()

        self.bus.publish(
            PatientTransferred(
                actor=self.actor,
                admission_id=admission.id,
                patient_id=admission.patient_id,
                from_bed_id=from_bed_id,
                to_bed_id=target.id,
                to_ward_type=self._ward_type(target),
                reason=data.reason,
            ),
            self.session,
        )
        return self._reload(admission)

    def discharge(self, admission_id: str, data: DischargeRequest) -> Admission:
        admission = self._lock_active_admission(admission_id)
        bed = self._lock_beds([admission.current_bed_id])[admission.current_bed_id]

        now = utcnow_naive()
        self._close_current_assignment(admission, now)
        admission.status = AdmissionStatus.DISCHARGED
        admission.discharged_at = now
        admission.disposition = data.disposition
        admission.discharge_summary = data.summary
        bed.status = BedStatus.CLEANING
        self.session.flush()

        self.bus.publish(
            PatientDischarged(
                actor=self.actor,
                admission_id=admission.id,
                patient_id=admission.patient_id,
                bed_id=bed.id,
                disposition=data.disposition,
            ),
            self.session,
        )
        return self._reload(admission)

    def cancel(self, admission_id: str, data: CancelAdmissionRequest) -> Admission:
        """Void an admission entered in error. Downstream modules compensate (billing voids)."""
        admission = self._lock_active_admission(admission_id)
        now = utcnow_naive()
        if now - admission.admitted_at > CANCELLATION_WINDOW:
            raise BusinessRuleError(
                "Admissions older than 24 hours can't be cancelled; discharge the patient instead"
            )
        bed = self._lock_beds([admission.current_bed_id])[admission.current_bed_id]

        self._close_current_assignment(admission, now)
        admission.status = AdmissionStatus.CANCELLED
        admission.cancelled_at = now
        admission.cancellation_reason = data.reason
        bed.status = BedStatus.CLEANING  # someone may have used it: clean before reuse
        self.session.flush()

        self.bus.publish(
            AdmissionCancelled(
                actor=self.actor,
                admission_id=admission.id,
                patient_id=admission.patient_id,
                bed_id=bed.id,
                reason=data.reason,
            ),
            self.session,
        )
        return self._reload(admission)

    def get_admission(self, admission_id: str) -> Admission:
        admission = self.session.get(Admission, admission_id)
        if admission is None:
            raise NotFoundError(f"Admission {admission_id} not found")
        return admission

    def list_admissions(
        self,
        status: AdmissionStatus | None = None,
        patient_id: str | None = None,
        ward_id: str | None = None,
        limit: int = 100,
    ) -> list[Admission]:
        statement = select(Admission).order_by(Admission.admitted_at.desc()).limit(limit)
        if status is not None:
            statement = statement.where(Admission.status == status)
        if patient_id is not None:
            statement = statement.where(Admission.patient_id == patient_id)
        if ward_id is not None:
            statement = statement.join(Bed, Bed.id == Admission.current_bed_id).where(
                Bed.ward_id == ward_id
            )
        return list(self.session.scalars(statement))

    # --- Helpers -------------------------------------------------------------

    def _lock_beds(self, bed_ids: Iterable[str]) -> dict[str, Bed]:
        """Lock beds in ID order (consistent ordering prevents deadlocks)."""
        wanted = sorted(set(bed_ids))
        statement = (
            select(Bed)
            .where(Bed.id.in_(wanted))
            .order_by(Bed.id)
            .with_for_update()
            .execution_options(populate_existing=True)  # re-read after acquiring the lock
        )
        beds = {bed.id: bed for bed in self.session.scalars(statement)}
        missing = [bed_id for bed_id in wanted if bed_id not in beds]
        if missing:
            raise NotFoundError(f"Bed {missing[0]} not found")
        return beds

    def _lock_active_admission(self, admission_id: str) -> Admission:
        statement = (
            select(Admission)
            .where(Admission.id == admission_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        admission = self.session.scalars(statement).one_or_none()
        if admission is None:
            raise NotFoundError(f"Admission {admission_id} not found")
        if admission.status != AdmissionStatus.ADMITTED:
            raise BusinessRuleError(f"Admission is already {admission.status}")
        return admission

    def _ward_type(self, bed: Bed) -> str:
        ward = self.session.get(Ward, bed.ward_id)
        assert ward is not None  # beds.ward_id is a foreign key
        return ward.ward_type

    def _active_admission_id(self, patient_id: str) -> str | None:
        statement = select(Admission.id).where(
            Admission.patient_id == patient_id, Admission.status == AdmissionStatus.ADMITTED
        )
        return self.session.scalars(statement).first()

    def _close_current_assignment(self, admission: Admission, at: datetime) -> None:
        open_assignment = self.session.scalars(
            select(BedAssignment).where(
                BedAssignment.admission_id == admission.id, BedAssignment.ended_at.is_(None)
            )
        ).one()
        open_assignment.ended_at = at

    @staticmethod
    def _require_available(bed: Bed) -> None:
        if bed.status != BedStatus.AVAILABLE:
            raise ConflictError(f"Bed {bed.label} is {bed.status}, not available")

    def _flush_or_conflict(self) -> None:
        """Flush, turning a violated uniqueness guarantee into a 409 instead of a 500."""
        try:
            self.session.flush()
        except IntegrityError as exc:
            detail = str(exc.orig)
            for marker, message in _UNIQUE_VIOLATIONS.items():
                if marker in detail:
                    raise ConflictError(message) from exc
            raise

    def _reload(self, admission: Admission) -> Admission:
        self.session.flush()
        self.session.refresh(admission, attribute_names=["movements"])
        return admission


def _census(counts: dict[str, int]) -> WardCensus:
    total = sum(counts.values())
    occupied = counts.get(BedStatus.OCCUPIED, 0)
    out_of_service = counts.get(BedStatus.OUT_OF_SERVICE, 0)
    in_service = total - out_of_service
    return WardCensus(
        total=total,
        available=counts.get(BedStatus.AVAILABLE, 0),
        occupied=occupied,
        cleaning=counts.get(BedStatus.CLEANING, 0),
        out_of_service=out_of_service,
        occupancy_rate=round(occupied / in_service, 3) if in_service else 0.0,
    )
