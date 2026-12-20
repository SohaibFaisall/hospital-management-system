# ADR-0007: Bed management as a locked state machine with database-enforced invariants

- **Status:** Accepted
- **Date:** 2026-12-20

## Context

Admissions & Beds is the module where concurrency matters most. Several ward staff can
act on the same beds at the same time, and two invariants must never break:

1. **A bed holds at most one patient.**
2. **A patient has at most one active admission.**

A transfer touches two beds at once, which adds a third risk: **deadlock**.

## Decision

### 1. An explicit bed state machine

```mermaid
stateDiagram-v2
    [*] --> available
    available --> occupied: admit / transfer in
    occupied --> cleaning: discharge / transfer out
    cleaning --> available: housekeeping
    available --> out_of_service: housekeeping
    cleaning --> out_of_service: housekeeping
    out_of_service --> available: housekeeping
    available --> cleaning: housekeeping
```

Occupancy changes **only** through admit, transfer and discharge. The housekeeping
endpoint refuses to touch an occupied bed. A discharged bed goes to `cleaning`,
never straight to `available`, which models real infection-control practice.

### 2. Two layers of protection for each invariant

| Invariant | Application layer | Database layer (backstop) |
|---|---|---|
| One patient per bed | `SELECT … FOR UPDATE` on the bed, then check it is available | Partial unique index on `admissions(current_bed_id) WHERE status = 'admitted'` |
| One active admission per patient | Check for an existing active admission | Partial unique index on `admissions(patient_id) WHERE status = 'admitted'` |
| Discharge data is complete | Service sets status, time and disposition together | `CHECK` constraint ties all three together |

If a race ever slips past the application checks, the index violation is turned into
a clean `409 Conflict`, not a `500`.

### 3. Deadlock prevention through lock ordering

Every operation that needs several beds locks them **sorted by ID**. Two transfers
that cross (A: bed 1 → 2, B: bed 2 → 1) then queue behind each other instead of each
holding one bed and waiting for the other.

### 4. Movement history

Each stay in a bed is a `bed_assignments` row (`started_at` / `ended_at`). The
admission keeps `current_bed_id` for fast lookups, and the history answers
"where was this patient on Tuesday night?" (contact tracing, billing by ward).

## Evidence

`tests/test_concurrency.py`, run against PostgreSQL:

| Test | Result |
|---|---|
| 10 patients admitted to the same bed at once | exactly 1 succeeds, 9 get 409 |
| 1 patient admitted to 10 different beds at once | exactly 1 succeeds, 9 get 409 |
| 10 crossing transfers (bed 1 ↔ bed 2) at once | all 10 end cleanly in 409 |

**Deadlock experiment:** the window between the two lock calls is only microseconds,
so the crossing-transfer race rarely shows up naturally. To prove the protection
works, a 0.2 s pause was injected between the two locks, in a temporary copy only:

| Lock order | Result (2 runs each) |
|---|---|
| Request order | failed both times: PostgreSQL `deadlock detected` |
| Sorted by ID (shipped) | passed both times |

## Consequences

- ✅ Bed double-occupancy is impossible even if the application code has a bug.
- ✅ Admission events (`PatientAdmitted`, `PatientDischarged`) are the hook for the
  planned **Billing** saga.
- ⚠️ Partial unique indexes are PostgreSQL/SQLite features. A move to a database
  without them would need a different backstop.
- ⚠️ In Phase 2, *Admissions* and *Patients* live in different services, so the
  `patient_exists` check becomes a network call that can fail. That trade-off is
  part of the research comparison.
