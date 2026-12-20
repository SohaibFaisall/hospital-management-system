# ADR-0003: Synchronous in-process event bus, same transaction

- **Status:** Accepted
- **Date:** 2026-12-20

## Context

Modules must react to each other's changes (for example, audit must record every
booking) without importing each other. In a hospital, an access or change that
leaves no audit trail is a compliance failure, so audit cannot be "best effort".

## Decision

Use a minimal in-process `EventBus`:

- Handlers run **synchronously** inside the publisher's database session.
- The audit module subscribes to **all** events.
- The request's single transaction commits the business change and its audit
  entry together, or rolls both back.

## Alternatives considered

| Option | Rejected because |
|---|---|
| Fire-and-forget background tasks | Audit entry can be lost if the process dies |
| Message broker (RabbitMQ/Kafka) now | Adds distributed complexity before it is needed |
| Database triggers | Hides logic from the application, hard to test |

## Consequences

- ✅ Strong guarantee: no change without an audit entry.
- ✅ Event classes are already the contracts for Phase 2.
- ⚠️ A slow handler slows the request. Acceptable while handlers are only DB writes.
- 🔜 **Phase 2 migration:** events are written to an *outbox* table in the same
  transaction and relayed to a broker. This keeps the guarantee across services.
