"""Request-scoped dependencies shared by all modules."""

from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from hms.shared.db import get_session
from hms.shared.events import EventBus


def get_actor(x_actor_id: Annotated[str | None, Header(max_length=100)] = None) -> str:
    """Who is making the request.

    Placeholder until Keycloak/OIDC is added: the caller states its identity in
    the `X-Actor-Id` header. Never trust this in production.
    """
    return x_actor_id or "anonymous"


def get_event_bus(request: Request) -> EventBus:
    return request.app.state.bus


# scope="function": commit BEFORE the response is sent. FastAPI's default ("request")
# would commit afterwards, so a failed commit could reach the client as a 201.
SessionDep = Annotated[Session, Depends(get_session, scope="function")]
BusDep = Annotated[EventBus, Depends(get_event_bus)]
ActorDep = Annotated[str, Depends(get_actor)]
