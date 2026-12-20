from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from hms.modules.billing.models import AccountStatus
from hms.modules.billing.schemas import (
    AccountRead,
    AccountSummary,
    PaymentCreate,
    TariffRead,
    TariffUpdate,
)
from hms.modules.billing.service import BillingService
from hms.shared.auth import Role, allow
from hms.shared.context import ActorDep, BusDep, SessionDep
from hms.shared.routing import TransactionalRoute

router = APIRouter(prefix="/billing", tags=["billing"], route_class=TransactionalRoute)


def get_billing_service(session: SessionDep, bus: BusDep, actor: ActorDep) -> BillingService:
    return BillingService(session, bus, actor)


ServiceDep = Annotated[BillingService, Depends(get_billing_service)]


@router.get("/accounts", response_model=list[AccountSummary], dependencies=allow(Role.BILLING))
def list_accounts(
    service: ServiceDep,
    status: AccountStatus | None = None,
    patient_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> Any:
    return service.list_accounts(status, patient_id, limit)


@router.get("/accounts/{account_id}", response_model=AccountRead, dependencies=allow(Role.BILLING))
def get_account(account_id: str, service: ServiceDep) -> Any:
    return service.get_account(account_id)


@router.post(
    "/accounts/{account_id}/payments",
    status_code=201,
    response_model=AccountRead,
    dependencies=allow(Role.BILLING),
)
def record_payment(account_id: str, data: PaymentCreate, service: ServiceDep) -> Any:
    return service.record_payment(account_id, data)


@router.get(
    "/tariffs", response_model=list[TariffRead], dependencies=allow(Role.BILLING, Role.ADMIN)
)
def list_tariffs(service: ServiceDep) -> Any:
    return service.list_tariffs()


@router.put("/tariffs/{code}", response_model=TariffRead, dependencies=allow(Role.ADMIN))
def update_tariff(code: str, data: TariffUpdate, service: ServiceDep) -> Any:
    return service.update_tariff(code, data)
