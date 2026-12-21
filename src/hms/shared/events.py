"""Domain events and a minimal in-process event bus (see ADR-0003)."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from hms.shared.time import utcnow


@dataclass(frozen=True, kw_only=True)
class DomainEvent:
    """Something that happened in the domain. Subclasses add their own fields."""

    event_id: str = field(default_factory=lambda: str(uuid4()))
    occurred_at: datetime = field(default_factory=utcnow)
    actor: str = "system"

    @property
    def name(self) -> str:
        return type(self).__name__

    @property
    def subject_id(self) -> str | None:
        """The patient (or other entity) this event is about, used to build audit trails."""
        return None

    def payload(self) -> dict[str, Any]:
        data = asdict(self)
        for envelope_field in ("event_id", "occurred_at", "actor"):
            data.pop(envelope_field)
        return data


EventHandler = Callable[[DomainEvent, Session], None]


class EventBus:
    """Dispatches events synchronously, inside the publisher's transaction.

    A handler failure raises and rolls back the whole request, so a change can
    never be committed without its audit entry.

    Catch-all handlers (the audit log) run first. When a handler reacts by publishing
    a follow-up event (discharge -> invoice), the cause is recorded before the effect.
    """

    def __init__(self) -> None:
        self._handlers: dict[type[DomainEvent], list[EventHandler]] = defaultdict(list)
        self._catch_all: list[EventHandler] = []

    def subscribe(self, event_type: type[DomainEvent], handler: EventHandler) -> None:
        self._handlers[event_type].append(handler)

    def subscribe_all(self, handler: EventHandler) -> None:
        self._catch_all.append(handler)

    def publish(self, event: DomainEvent, session: Session) -> None:
        for handler in self._catch_all:
            handler(event, session)
        for handler in self._handlers[type(event)]:
            handler(event, session)

    def deliver(self, event: DomainEvent, session: Session) -> None:
        """Run the type-specific handlers only, never the catch-alls.

        Used by consumers of events that arrived from another service: the audit and
        outbox catch-alls already ran where the event was published, so running them
        here would record it a second time.
        """
        for handler in self._handlers[type(event)]:
            handler(event, session)
