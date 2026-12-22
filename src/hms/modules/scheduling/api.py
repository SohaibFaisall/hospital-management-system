from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from hms.modules.scheduling import public
from hms.modules.scheduling.schemas import (
    AppointmentCancel,
    AppointmentCreate,
    AppointmentRead,
    PractitionerCreate,
    PractitionerRead,
)
from hms.modules.scheduling.service import SchedulingService
from hms.shared.auth import CLINICAL_STAFF, Role, allow, get_principal
from hms.shared.context import ActorDep, BusDep, SessionDep
from hms.shared.directory import DirectoryDep
from hms.shared.routing import TransactionalRoute

router = APIRouter(tags=["scheduling"], route_class=TransactionalRoute)


def get_scheduling_service(
    session: SessionDep, bus: BusDep, actor: ActorDep, directory: DirectoryDep
) -> SchedulingService:
    return SchedulingService(session, bus, actor, directory)


ServiceDep = Annotated[SchedulingService, Depends(get_scheduling_service)]


@router.post(
    "/practitioners",
    status_code=201,
    response_model=PractitionerRead,
    dependencies=allow(Role.ADMIN),
)
def add_practitioner(data: PractitionerCreate, service: ServiceDep) -> Any:
    return service.add_practitioner(data)


@router.get(
    "/practitioners",
    response_model=list[PractitionerRead],
    dependencies=allow(*CLINICAL_STAFF, Role.ADMIN),
)
def list_practitioners(service: ServiceDep) -> Any:
    return service.list_practitioners()


@router.post(
    "/appointments",
    status_code=201,
    response_model=AppointmentRead,
    dependencies=allow(Role.RECEPTIONIST, Role.DOCTOR),
)
def book_appointment(data: AppointmentCreate, service: ServiceDep) -> Any:
    return service.book(data)


@router.post(
    "/appointments/{appointment_id}/cancel",
    response_model=AppointmentRead,
    dependencies=allow(Role.RECEPTIONIST, Role.DOCTOR),
)
def cancel_appointment(appointment_id: str, data: AppointmentCancel, service: ServiceDep) -> Any:
    return service.cancel(appointment_id, data.reason)


@router.get(
    "/appointments", response_model=list[AppointmentRead], dependencies=allow(*CLINICAL_STAFF)
)
def list_appointments(
    service: ServiceDep,
    practitioner_id: Annotated[str, Query(min_length=1)],
    day: Annotated[date, Query(description="UTC calendar day, YYYY-MM-DD")],
) -> Any:
    return service.list_for_day(practitioner_id, day)


# For the other services (the gateway does not expose it). Any signed-in user may ask.
internal_router = APIRouter(
    prefix="/internal/practitioners",
    route_class=TransactionalRoute,
    include_in_schema=False,
    dependencies=[Depends(get_principal)],
)


@internal_router.get("/{practitioner_id}/exists")
def practitioner_exists(practitioner_id: str, session: SessionDep) -> dict[str, bool]:
    return {"exists": public.practitioner_exists(session, practitioner_id)}
