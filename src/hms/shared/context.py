"""Request-scoped dependencies shared by all modules."""

from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from hms.shared.auth import PrincipalDep
from hms.shared.db import get_session
from hms.shared.events import EventBus


def get_actor(principal: PrincipalDep) -> str:
    """Who is making the request: the username from the verified access token.

    This is what the audit log records, so it can't be spoofed by the caller.
    """
    return principal.username


def get_event_bus(request: Request) -> EventBus:
    return request.app.state.bus


# scope="function": commit BEFORE the response is sent. FastAPI's default ("request")
# would commit afterwards, so a failed commit could reach the client as a 201.
SessionDep = Annotated[Session, Depends(get_session, scope="function")]
BusDep = Annotated[EventBus, Depends(get_event_bus)]
ActorDep = Annotated[str, Depends(get_actor)]
