from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from hms.modules.scheduling.events import AppointmentBooked, AppointmentCancelled
from hms.modules.scheduling.models import Appointment, AppointmentStatus, Practitioner
from hms.modules.scheduling.schemas import AppointmentCreate, PractitionerCreate
from hms.shared.directory import Directory
from hms.shared.errors import BusinessRuleError, ConflictError, NotFoundError
from hms.shared.events import EventBus
from hms.shared.time import as_utc, to_utc_naive, utcnow_naive


class SchedulingService:
    def __init__(self, session: Session, bus: EventBus, actor: str, directory: Directory) -> None:
        self.session = session
        self.bus = bus
        self.actor = actor
        self.directory = directory

    # --- Practitioners -------------------------------------------------------

    def add_practitioner(self, data: PractitionerCreate) -> Practitioner:
        practitioner = Practitioner(**data.model_dump())
        self.session.add(practitioner)
        self.session.flush()
        return practitioner

    def list_practitioners(self) -> list[Practitioner]:
        return list(self.session.scalars(select(Practitioner).order_by(Practitioner.full_name)))

    # --- Appointments --------------------------------------------------------

    def book(self, data: AppointmentCreate) -> Appointment:
        start = to_utc_naive(data.start_at)
        end = start + timedelta(minutes=data.duration_minutes)
        if start <= utcnow_naive():
            raise BusinessRuleError("Appointments must start in the future")

        if not self.directory.patient_exists(self.session, data.patient_id):
            raise NotFoundError(f"Patient {data.patient_id} not found")
        if self.directory.patient_is_admitted(self.session, data.patient_id):
            raise ConflictError("Patient is currently admitted")

        # Lock the practitioner row so two concurrent bookings for the same doctor
        # are serialised. PostgreSQL enforces this; SQLite ignores FOR UPDATE.
        practitioner = self.session.scalars(
            select(Practitioner).where(Practitioner.id == data.practitioner_id).with_for_update()
        ).one_or_none()
        if practitioner is None:
            raise NotFoundError(f"Practitioner {data.practitioner_id} not found")

        if self._has_overlap(Appointment.practitioner_id == practitioner.id, start, end):
            raise ConflictError("Practitioner already has an appointment in this time slot")
        if self._has_overlap(Appointment.patient_id == data.patient_id, start, end):
            raise ConflictError("Patient already has an appointment in this time slot")

        appointment = Appointment(
            patient_id=data.patient_id,
            practitioner_id=practitioner.id,
            start_at=start,
            end_at=end,
            reason=data.reason,
        )
        self.session.add(appointment)
        self.session.flush()
        self.bus.publish(
            AppointmentBooked(
                actor=self.actor,
                appointment_id=appointment.id,
                patient_id=appointment.patient_id,
                practitioner_id=appointment.practitioner_id,
                start_at=as_utc(start),
                end_at=as_utc(end),
            ),
            self.session,
        )
        return appointment

    def cancel(self, appointment_id: str, reason: str) -> Appointment:
        appointment = self.session.get(Appointment, appointment_id)
        if appointment is None:
            raise NotFoundError(f"Appointment {appointment_id} not found")
        if appointment.status != AppointmentStatus.BOOKED:
            raise BusinessRuleError(f"Cannot cancel an appointment that is {appointment.status}")

        appointment.status = AppointmentStatus.CANCELLED
        appointment.cancellation_reason = reason
        self.bus.publish(
            AppointmentCancelled(
                actor=self.actor,
                appointment_id=appointment.id,
                patient_id=appointment.patient_id,
                reason=reason,
            ),
            self.session,
        )
        return appointment

    def list_for_day(self, practitioner_id: str, day: date) -> list[Appointment]:
        """All appointments for one practitioner on one UTC calendar day."""
        day_start = datetime.combine(day, time.min)
        statement = (
            select(Appointment)
            .where(
                Appointment.practitioner_id == practitioner_id,
                Appointment.start_at >= day_start,
                Appointment.start_at < day_start + timedelta(days=1),
            )
            .order_by(Appointment.start_at)
        )
        return list(self.session.scalars(statement))

    def _has_overlap(self, owner_clause, start: datetime, end: datetime) -> bool:
        # Two intervals [a, b) and [c, d) overlap when a < d and c < b.
        statement = (
            select(Appointment.id)
            .where(
                owner_clause,
                Appointment.status == AppointmentStatus.BOOKED,
                Appointment.start_at < end,
                Appointment.end_at > start,
            )
            .limit(1)
        )
        return self.session.scalars(statement).first() is not None
