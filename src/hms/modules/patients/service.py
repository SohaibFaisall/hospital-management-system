from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from hms.modules.patients.events import PatientRecordViewed, PatientRegistered
from hms.modules.patients.models import Patient
from hms.modules.patients.schemas import PatientCreate
from hms.shared.errors import ConflictError, NotFoundError
from hms.shared.events import EventBus


class PatientService:
    def __init__(self, session: Session, bus: EventBus, actor: str) -> None:
        self.session = session
        self.bus = bus
        self.actor = actor

    def register(self, data: PatientCreate) -> Patient:
        duplicate = self._find_possible_duplicate(data)
        if duplicate is not None:
            raise ConflictError(f"Possible duplicate of existing patient {duplicate.mrn}")

        patient = Patient(**data.model_dump())
        self.session.add(patient)
        self.session.flush()  # assigns id and MRN
        self.bus.publish(
            PatientRegistered(actor=self.actor, patient_id=patient.id, mrn=patient.mrn),
            self.session,
        )
        return patient

    def get(self, patient_id: str, *, view: str = "summary") -> Patient:
        patient = self.session.get(Patient, patient_id)
        if patient is None:
            raise NotFoundError(f"Patient {patient_id} not found")
        self.bus.publish(
            PatientRecordViewed(actor=self.actor, patient_id=patient.id, view=view),
            self.session,
        )
        return patient

    def search(self, query: str, limit: int = 20) -> list[Patient]:
        pattern = f"%{query.lower()}%"
        statement = (
            select(Patient)
            .where(
                or_(
                    func.lower(Patient.given_name).like(pattern),
                    func.lower(Patient.family_name).like(pattern),
                    func.lower(Patient.mrn).like(pattern),
                )
            )
            .order_by(Patient.family_name, Patient.given_name)
            .limit(limit)
        )
        return list(self.session.scalars(statement))

    def _find_possible_duplicate(self, data: PatientCreate) -> Patient | None:
        """Same name and birth date, ignoring case. A simple master-patient-index rule.

        Both sides are lowercased by the database. Mixing Python's lower() with SQL's
        let "Óscar" through twice on SQLite, whose lower() only folds A-Z.
        """
        statement = select(Patient).where(
            func.lower(Patient.given_name) == func.lower(data.given_name),
            func.lower(Patient.family_name) == func.lower(data.family_name),
            Patient.birth_date == data.birth_date,
        )
        return self.session.scalars(statement).first()
