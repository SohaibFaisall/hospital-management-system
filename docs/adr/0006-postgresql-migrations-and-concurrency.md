# ADR-0006: PostgreSQL, Alembic migrations, and explicit concurrency control

- **Status:** Accepted
- **Date:** 2026-12-20
- **Supersedes:** the "SQLite in development" part of ADR-0002

## Context

SQLite hid two real race conditions because, in tests, only one request ran at a time.
A hospital system will get concurrent requests (several receptionists booking at once),
and the evaluation needs a production-grade database.

## Decision

1. **PostgreSQL 17 in Docker** (`compose.yaml`) is the development and evaluation database.
   SQLite stays only for the fast in-memory unit test run.
2. **Alembic migrations** own the schema. `create_all` is used only for throwaway test
   databases. `alembic check` confirms the models and migrations match.
3. **The test suite runs on both databases.** On PostgreSQL the schema is built by
   downgrading to empty and upgrading to head, so every migration is exercised.
4. **Explicit locking where an invariant spans rows:**

| Invariant | Race without a lock | Mechanism |
|---|---|---|
| A practitioner has no overlapping bookings | Two requests both see the slot free and both insert | `SELECT … FOR UPDATE` on the practitioner row |
| The audit hash chain is linear | Two requests both chain onto the same last entry, so the chain forks | `pg_advisory_xact_lock` held until commit |

5. **Database-level safeguards** (defence in depth):
   - `CHECK` constraints on gender codes, appointment status and time order.
   - A trigger that rejects `UPDATE`/`DELETE` on `audit_log`. The hash chain
     catches anyone privileged enough to disable it.

## Evidence

`tests/test_concurrency.py` releases 10 simultaneous requests through a thread barrier.
With the locks removed (experiment run on 2026-12-20):

| Test | Without locks | With locks |
|---|---|---|
| 10 bookings, same doctor and slot | 3–5 succeeded (double booking) | exactly 1 succeeded |
| 10 concurrent registrations | audit chain verification failed | chain valid, 10 entries |

## Consequences

- ✅ Correct under concurrency, and proven by tests that fail when protection is removed.
- ⚠️ The audit lock serialises *all* writes at the audit step. That's a throughput ceiling
  for the monolith, to be measured in the load tests and compared with Phase 2,
  where audit becomes an asynchronous consumer.
- ⚠️ The patient-side overlap check (one patient, two doctors) is not locked. A rare
  race remains possible. Planned fix: a PostgreSQL exclusion constraint over
  `(patient_id, tsrange(start_at, end_at))` with `btree_gist`.
- ⚠️ Running the app now needs Docker. The README gives a one-line start command.
