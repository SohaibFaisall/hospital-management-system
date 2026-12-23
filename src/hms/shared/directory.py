"""The Directory port: whether a record that another module owns exists (ADR-0005).

A module asks through this interface, so it doesn't know where the other module runs.
The monolith answers with a function call (`hms.main.LocalDirectory`), a service with an
HTTP call (`hms.services.http_directory.HttpDirectory`).
"""

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Annotated, Protocol

from fastapi import Depends, Request
from sqlalchemy.orm import Session


class Directory(Protocol):
    def patient_exists(self, session: Session, patient_id: str) -> bool: ...

    def practitioner_exists(self, session: Session, practitioner_id: str) -> bool: ...

    def patient_is_admitted(self, session: Session, patient_id: str) -> bool: ...


@dataclass
class CallBudget:
    """The time one request has for all its calls to other services.

    `deadline` is on the `time.monotonic` clock; the first remote call sets it.
    """

    deadline: float | None = None


call_budget: ContextVar[CallBudget | None] = ContextVar("call_budget", default=None)


async def get_directory(request: Request) -> Directory:
    """Async, so the request's new budget is visible to the endpoint's thread."""
    call_budget.set(CallBudget())
    return request.app.state.directory


DirectoryDep = Annotated[Directory, Depends(get_directory)]
