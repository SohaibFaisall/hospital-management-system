import json
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from hms.modules.audit import service
from hms.shared.auth import Role, allow
from hms.shared.context import SessionDep
from hms.shared.routing import TransactionalRoute
from hms.shared.time import UtcDatetime

router = APIRouter(prefix="/audit", tags=["audit"], route_class=TransactionalRoute)


class AuditEntryRead(BaseModel):
    id: int
    event_id: str
    event_name: str
    actor: str
    subject_id: str | None
    occurred_at: UtcDatetime
    payload: dict[str, Any]
    hash: str


class ChainVerificationRead(BaseModel):
    valid: bool
    entries_checked: int
    first_invalid_entry_id: int | None


@router.get("", response_model=list[AuditEntryRead], dependencies=allow(Role.AUDITOR))
def list_audit_entries(
    session: SessionDep,
    subject_id: Annotated[str | None, Query(description="e.g. a patient ID")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> Any:
    return [
        AuditEntryRead(
            id=entry.id,
            event_id=entry.event_id,
            event_name=entry.event_name,
            actor=entry.actor,
            subject_id=entry.subject_id,
            occurred_at=entry.occurred_at,
            payload=json.loads(entry.payload),
            hash=entry.hash,
        )
        for entry in service.list_entries(session, subject_id, limit)
    ]


@router.get("/verify", response_model=ChainVerificationRead, dependencies=allow(Role.AUDITOR))
def verify_audit_chain(session: SessionDep) -> Any:
    return service.verify_chain(session)
