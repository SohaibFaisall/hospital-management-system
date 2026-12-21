"""The transactional outbox: events are written next to the change that caused them.

`OutboxWriter` is an event-bus catch-all handler. It adds one row to the publisher's own
session, so the row commits or rolls back together with the change (the same guarantee the
audit log has). A relay (`hms.shared.relay`) later publishes the rows to the broker.
"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, Integer, LargeBinary, String, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from hms.shared import event_codec
from hms.shared.db import Base
from hms.shared.events import DomainEvent
from hms.shared.time import utcnow


class OutboxMessage(Base):
    """An event waiting to be published (`sent_at` is null) or already published."""

    __tablename__ = "outbox"
    __table_args__ = (
        # The relay only ever looks at unsent rows, so index just those.
        Index(
            "ix_outbox_unsent",
            "id",
            postgresql_where=text("sent_at IS NULL"),
            sqlite_where=text("sent_at IS NULL"),
        ),
    )

    # SQLite only auto-increments an INTEGER primary key.
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    event_id: Mapped[str] = mapped_column(String(36), unique=True)
    routing_key: Mapped[str] = mapped_column(String(150))
    body: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OutboxWriter:
    """Subscribe with `bus.subscribe_all(OutboxWriter("<service>"))`."""

    def __init__(self, service: str) -> None:
        self.service = service

    def __call__(self, event: DomainEvent, session: Session) -> None:
        session.add(
            OutboxMessage(
                event_id=event.event_id,
                routing_key=event_codec.routing_key(self.service, event),
                body=event_codec.encode(event),
            )
        )
