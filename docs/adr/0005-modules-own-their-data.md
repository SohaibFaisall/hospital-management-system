# ADR-0005: Each module owns its tables, no cross-module foreign keys

- **Status:** Accepted
- **Date:** 2026-12-20

## Context

In Phase 2 each module becomes a service with its own database. Foreign keys
across module tables (for example `appointments.patient_id → patients.id`) would
have to be removed then, and code relying on database joins would break.

## Decision

- Foreign keys are allowed **only within** a module
  (`appointments.practitioner_id → practitioners.id` is fine).
- References to another module's entities are stored as plain IDs.
- Their existence is checked through that module's `public.py`
  (for example `patients.public.patient_exists`).

## Consequences

- ✅ Splitting into services needs no schema redesign.
- ✅ The integrity check becomes an API call in Phase 2. That's a measurable cost
  the study can report.
- ⚠️ The database can't stop orphaned references. A patient-merge or deletion
  flow must publish events that dependent modules handle.
