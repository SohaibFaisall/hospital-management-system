from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from hms.modules.patients import public
from hms.modules.patients.fhir import to_fhir_patient
from hms.modules.patients.schemas import PatientCreate, PatientRead
from hms.modules.patients.service import PatientService
from hms.shared.auth import CLINICAL_STAFF, Role, allow, get_principal
from hms.shared.context import ActorDep, BusDep, SessionDep
from hms.shared.routing import TransactionalRoute

router = APIRouter(prefix="/patients", tags=["patients"], route_class=TransactionalRoute)


def get_patient_service(session: SessionDep, bus: BusDep, actor: ActorDep) -> PatientService:
    return PatientService(session, bus, actor)


ServiceDep = Annotated[PatientService, Depends(get_patient_service)]


@router.post("", status_code=201, response_model=PatientRead, dependencies=allow(Role.RECEPTIONIST))
def register_patient(data: PatientCreate, service: ServiceDep) -> Any:
    return service.register(data)


@router.get("", response_model=list[PatientRead], dependencies=allow(*CLINICAL_STAFF))
def search_patients(
    service: ServiceDep,
    q: Annotated[str, Query(min_length=2, max_length=100, description="Name or MRN")],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Any:
    return service.search(q, limit)


@router.get("/{patient_id}", response_model=PatientRead, dependencies=allow(*CLINICAL_STAFF))
def get_patient(patient_id: str, service: ServiceDep) -> Any:
    return service.get(patient_id)


@router.get(
    "/{patient_id}/fhir",
    summary="Patient as an HL7 FHIR R4 resource",
    dependencies=allow(Role.NURSE, Role.DOCTOR),
)
def get_patient_fhir(patient_id: str, service: ServiceDep) -> dict[str, Any]:
    return to_fhir_patient(service.get(patient_id, view="fhir"))


# For the other services (the gateway does not expose it). Any signed-in user may ask; it
# isn't viewing the record, so it isn't audited.
internal_router = APIRouter(
    prefix="/internal/patients",
    route_class=TransactionalRoute,
    include_in_schema=False,
    dependencies=[Depends(get_principal)],
)


@internal_router.get("/{patient_id}/exists")
def patient_exists(patient_id: str, session: SessionDep) -> dict[str, bool]:
    return {"exists": public.patient_exists(session, patient_id)}
