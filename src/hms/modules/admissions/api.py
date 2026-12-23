from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from hms.modules.admissions import public
from hms.modules.admissions.models import AdmissionStatus, BedStatus
from hms.modules.admissions.schemas import (
    AdmissionCreate,
    AdmissionRead,
    BedCreate,
    BedRead,
    BedStatusChange,
    CancelAdmissionRequest,
    DischargeRequest,
    TransferRequest,
    WardCreate,
    WardRead,
    WardWithCensus,
)
from hms.modules.admissions.service import AdmissionsService
from hms.shared.auth import CLINICAL_STAFF, Role, allow, get_principal
from hms.shared.context import ActorDep, BusDep, SessionDep
from hms.shared.directory import DirectoryDep
from hms.shared.routing import TransactionalRoute

router = APIRouter(tags=["admissions"], route_class=TransactionalRoute)


def get_admissions_service(
    session: SessionDep, bus: BusDep, actor: ActorDep, directory: DirectoryDep
) -> AdmissionsService:
    return AdmissionsService(session, bus, actor, directory)


ServiceDep = Annotated[AdmissionsService, Depends(get_admissions_service)]


# --- Wards and beds ----------------------------------------------------------


@router.post("/wards", status_code=201, response_model=WardRead, dependencies=allow(Role.ADMIN))
def create_ward(data: WardCreate, service: ServiceDep) -> Any:
    return service.create_ward(data)


@router.get(
    "/wards",
    response_model=list[WardWithCensus],
    summary="Wards with live bed census",
    dependencies=allow(*CLINICAL_STAFF, Role.ADMIN),
)
def list_wards(service: ServiceDep) -> Any:
    return [
        WardWithCensus(
            id=ward.id, code=ward.code, name=ward.name, ward_type=ward.ward_type, census=census
        )
        for ward, census in service.list_wards_with_census()
    ]


@router.post(
    "/wards/{ward_id}/beds", status_code=201, response_model=BedRead, dependencies=allow(Role.ADMIN)
)
def add_bed(ward_id: str, data: BedCreate, service: ServiceDep) -> Any:
    return service.add_bed(ward_id, data)


@router.get(
    "/wards/{ward_id}/beds",
    response_model=list[BedRead],
    dependencies=allow(*CLINICAL_STAFF, Role.ADMIN),
)
def list_beds(ward_id: str, service: ServiceDep, status: BedStatus | None = None) -> Any:
    return service.list_beds(ward_id, status)


@router.post(
    "/beds/{bed_id}/status",
    response_model=BedRead,
    summary="Housekeeping status change",
    dependencies=allow(Role.NURSE, Role.ADMIN),
)
def change_bed_status(bed_id: str, data: BedStatusChange, service: ServiceDep) -> Any:
    return service.change_bed_status(bed_id, data)


# --- Admissions --------------------------------------------------------------


@router.post(
    "/admissions", status_code=201, response_model=AdmissionRead, dependencies=allow(Role.DOCTOR)
)
def admit_patient(data: AdmissionCreate, service: ServiceDep) -> Any:
    return service.admit(data)


@router.get("/admissions", response_model=list[AdmissionRead], dependencies=allow(*CLINICAL_STAFF))
def list_admissions(
    service: ServiceDep,
    status: AdmissionStatus | None = None,
    patient_id: str | None = None,
    ward_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> Any:
    return service.list_admissions(status, patient_id, ward_id, limit)


@router.get(
    "/admissions/{admission_id}", response_model=AdmissionRead, dependencies=allow(*CLINICAL_STAFF)
)
def get_admission(admission_id: str, service: ServiceDep) -> Any:
    return service.get_admission(admission_id)


@router.post(
    "/admissions/{admission_id}/transfer",
    response_model=AdmissionRead,
    dependencies=allow(Role.DOCTOR, Role.NURSE),
)
def transfer_patient(admission_id: str, data: TransferRequest, service: ServiceDep) -> Any:
    return service.transfer(admission_id, data)


@router.post(
    "/admissions/{admission_id}/discharge",
    response_model=AdmissionRead,
    dependencies=allow(Role.DOCTOR),
)
def discharge_patient(admission_id: str, data: DischargeRequest, service: ServiceDep) -> Any:
    return service.discharge(admission_id, data)


@router.post(
    "/admissions/{admission_id}/cancel",
    response_model=AdmissionRead,
    summary="Cancel an admission entered in error (within 24 hours)",
    dependencies=allow(Role.DOCTOR),
)
def cancel_admission(admission_id: str, data: CancelAdmissionRequest, service: ServiceDep) -> Any:
    return service.cancel(admission_id, data)


# For the other services (the gateway does not expose it). Any signed-in user may ask.
internal_router = APIRouter(
    prefix="/internal/admitted-patients",
    route_class=TransactionalRoute,
    include_in_schema=False,
    dependencies=[Depends(get_principal)],
)


@internal_router.get("/{patient_id}/exists")
def patient_is_admitted(patient_id: str, session: SessionDep) -> dict[str, bool]:
    return {"exists": public.patient_is_admitted(session, patient_id)}
