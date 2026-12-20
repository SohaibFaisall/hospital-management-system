import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from hms.modules.audit.models import AuditEntry
from hms.shared.errors import ServiceUnavailableError
from hms.shared.events import DomainEvent, EventBus
from hms.shared.time import to_utc_naive

GENESIS_HASH = "0" * 64

# Arbitrary constant identifying the audit-chain lock ("HMSA" in ASCII).
AUDIT_CHAIN_LOCK_KEY = 0x484D5341
DEFAULT_LOCK_TIMEOUT_MS = 5000
LOCK_NOT_AVAILABLE = "55P03"  # PostgreSQL SQLSTATE when lock_timeout expires


def _json_default(value: Any) -> str:
    if isinstance(value, datetime | date):
        return value.isoformat()
    raise TypeError(f"Cannot serialise {type(value).__name__} for the audit log")


def compute_hash(
    *,
    prev_hash: str,
    event_id: str,
    event_name: str,
    actor: str,
    subject_id: str | None,
    occurred_at: datetime,
    payload: str,
) -> str:
    canonical = json.dumps(
        [prev_hash, event_id, event_name, actor, subject_id, occurred_at.isoformat(), payload],
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_event(
    event: DomainEvent, session: Session, *, lock_timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS
) -> None:
    """Event-bus handler: appends the event to the hash chain in the current transaction."""
    _lock_chain(session, lock_timeout_ms)
    # Idempotent consumer: a redelivered event (possible with a broker) is recorded once.
    # Checked after taking the lock, so two copies racing each other can't both pass.
    if session.scalars(select(AuditEntry.id).where(AuditEntry.event_id == event.event_id)).first():
        return
    last = session.scalars(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(1)).first()
    prev_hash = last.hash if last else GENESIS_HASH
    occurred_at = to_utc_naive(event.occurred_at)
    payload = json.dumps(event.payload(), default=_json_default, sort_keys=True)

    entry = AuditEntry(
        event_id=event.event_id,
        event_name=event.name,
        actor=event.actor,
        subject_id=event.subject_id,
        occurred_at=occurred_at,
        payload=payload,
        prev_hash=prev_hash,
        hash=compute_hash(
            prev_hash=prev_hash,
            event_id=event.event_id,
            event_name=event.name,
            actor=event.actor,
            subject_id=event.subject_id,
            occurred_at=occurred_at,
            payload=payload,
        ),
    )
    session.add(entry)
    # Flush so a second event in the same request chains onto this one.
    session.flush()


def _lock_chain(session: Session, timeout_ms: int) -> None:
    """Serialise appends so two concurrent requests can't both chain onto the same entry.

    Without this, both read the same "last hash" and the chain forks. The lock is held
    until the transaction ends. Its throughput cost is something the load tests measure.
    SQLite is only used for single-connection in-memory tests, where nothing runs concurrently.
    """
    if session.get_bind().dialect.name != "postgresql":
        return
    # Bounded wait: under overload, fail fast with 503 instead of queueing until the
    # connection pool times out (ADR-0011). Scoped to this one statement.
    session.execute(text("SELECT set_config('lock_timeout', :t, true)"), {"t": f"{timeout_ms}ms"})
    try:
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": AUDIT_CHAIN_LOCK_KEY})
    except OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) == LOCK_NOT_AVAILABLE:
            raise ServiceUnavailableError(
                "The audit log is busy, so this action wasn't recorded or applied. Try again."
            ) from exc
        raise
    session.execute(text("SELECT set_config('lock_timeout', '0', true)"))


@dataclass(frozen=True)
class ChainVerification:
    valid: bool
    entries_checked: int
    first_invalid_entry_id: int | None = None


def verify_chain(session: Session) -> ChainVerification:
    prev_hash = GENESIS_HASH
    checked = 0
    for entry in session.scalars(select(AuditEntry).order_by(AuditEntry.id)):
        expected = compute_hash(
            prev_hash=prev_hash,
            event_id=entry.event_id,
            event_name=entry.event_name,
            actor=entry.actor,
            subject_id=entry.subject_id,
            occurred_at=entry.occurred_at,
            payload=entry.payload,
        )
        if entry.prev_hash != prev_hash or entry.hash != expected:
            return ChainVerification(False, checked, entry.id)
        prev_hash = entry.hash
        checked += 1
    return ChainVerification(True, checked)


def list_entries(session: Session, subject_id: str | None, limit: int) -> list[AuditEntry]:
    statement = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(limit)
    if subject_id is not None:
        statement = statement.where(AuditEntry.subject_id == subject_id)
    return list(session.scalars(statement))


def register(bus: EventBus, lock_timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS) -> None:
    def record(event: DomainEvent, session: Session) -> None:
        record_event(event, session, lock_timeout_ms=lock_timeout_ms)

    bus.subscribe_all(record)
