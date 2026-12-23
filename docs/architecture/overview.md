# Architecture Overview

This document describes the Hospital Management System (HMS) using the
[C4 model](https://c4model.com): system context, containers, then the
components (modules) inside the application.

## Research question

> How does a **modular monolith** compare with a **microservices** decomposition
> of the same hospital information system in latency, throughput, fault
> isolation, resource cost and the effort needed to change it?

Phase 1 built the modular monolith, which this document describes. Phase 2 runs the same
modules as services, using the boundaries and events defined here
([ADR-0012](../adr/0012-microservices-decomposition.md)), and measures both under the same
traffic model (see [Evaluation](#evaluation)).

## Level 1: System context

```mermaid
flowchart LR
    receptionist([Receptionist])
    doctor([Doctor / Nurse])
    admin([Hospital admin])
    patient([Patient])

    hms[["Hospital Management System
    registers patients, schedules care,
    keeps an auditable record"]]

    sms[(SMS / Email gateway)]
    ehr[(External EHR / HIE
    via HL7 FHIR)]

    receptionist -- registers patients, books appointments --> hms
    doctor -- views records, manages visits --> hms
    admin -- reviews audit trail, manages staff --> hms
    patient -- views appointments --> hms
    hms -- reminders --> sms
    hms <-- FHIR R4 resources --> ehr
```

## Level 2: Containers

```mermaid
flowchart TB
    ui["Web UI
    (React, planned)"]
    api["HMS API
    Python · FastAPI
    modular monolith"]
    db[("PostgreSQL 17
    Docker, Alembic migrations")]
    idp["Identity provider
    Keycloak (OIDC)"]

    ui -- JSON/HTTPS --> api
    ui -- OIDC login --> idp
    api -- validates tokens --> idp
    api -- SQLAlchemy --> db
```

## Level 3: Modules inside the API

Each module owns its tables, its domain logic and its HTTP routes. Modules talk
to each other in only two ways (enforced by `tests/test_architecture.py`):

1. **Synchronous queries** through the other module's `public.py`.
2. **Domain events** published on the event bus, defined in the module's `events.py`.

```mermaid
flowchart LR
    subgraph patients[Patients module]
        p_api[api] --> p_svc[service] --> p_db[(patients)]
    end
    subgraph scheduling[Scheduling module]
        s_api[api] --> s_svc[service] --> s_db[(practitioners,
        appointments)]
    end
    subgraph admissions[Admissions & Beds module]
        ad_api[api] --> ad_svc[service] --> ad_db[(wards, beds,
        admissions,
        bed_assignments)]
    end
    subgraph billing[Billing module]
        b_api[api] --> b_svc[saga handlers] --> b_db[(accounts, segments,
        charge lines, payments)]
    end
    subgraph audit[Audit module]
        a_api[api] --> a_svc[service] --> a_db[(audit_log
        hash-chained)]
    end

    bus{{Event bus}}

    s_svc -- "public.patient_exists()" --> p_svc
    p_svc -- PatientRegistered, PatientRecordViewed --> bus
    ad_svc -- "public.patient_exists()" --> p_svc
    ad_svc -- "public.practitioner_exists()" --> s_svc
    s_svc -- AppointmentBooked, AppointmentCancelled --> bus
    ad_svc -- PatientAdmitted, PatientTransferred,
    PatientDischarged, AdmissionCancelled --> bus
    bus -- admission lifecycle --> b_svc
    b_svc -- InvoiceIssued, InvoicePaid,
    BillingAccountVoided --> bus
    bus -- every event, first --> a_svc
```

### Module status

| Module | Status | Key responsibility |
|---|---|---|
| Patients | ✅ Built | Registration, duplicate detection, FHIR `Patient` export |
| Scheduling | ✅ Built | Practitioners, appointments, double-booking prevention |
| Audit | ✅ Built | Append-only, tamper-evident log of every domain event |
| Identity & Access | ✅ Built | Keycloak OIDC tokens, least-privilege roles per endpoint ([ADR-0008](../adr/0008-keycloak-oidc-and-role-based-access.md)) |
| Admissions & Beds | ✅ Built | Admit / transfer / discharge, bed state machine, deadlock-free locking ([ADR-0007](../adr/0007-bed-management-state-machine.md)) |
| Clinical Records | Planned | Encounters, diagnoses, prescriptions (FHIR) |
| Pharmacy | Planned | Stock, dispensing, outbox-driven events |
| Billing | ✅ Built | Choreographed saga over admission events, with compensation ([ADR-0009](../adr/0009-billing-as-a-choreographed-saga.md)) |

## Key flows

### Booking an appointment

```mermaid
sequenceDiagram
    actor R as Receptionist
    participant S as Scheduling
    participant P as Patients (public)
    participant B as Event bus
    participant A as Audit

    R->>S: POST /appointments
    S->>P: patient_exists(patient_id)
    P-->>S: true
    S->>S: lock practitioner row, check overlaps
    S->>B: AppointmentBooked
    B->>A: record_event (same transaction)
    S-->>R: 201 Created
```

All writes, including the audit entry, commit in **one transaction**. If the
audit write fails, the booking is rolled back. A record change that leaves no
audit entry cannot happen ([ADR-0003](../adr/0003-in-process-event-bus.md)).

## Cross-cutting concerns

| Concern | Approach now | Approach later |
|---|---|---|
| Identity | Keycloak OIDC: RS256 JWTs checked against cached JWKS, 6 roles | Attribute-based rules (own-ward access), audit denied attempts |
| Audit | Hash chain + DB trigger blocking UPDATE/DELETE, record views included | Ship to WORM storage |
| Time | All timestamps stored as UTC | — |
| Data | Synthetic only ([ADR-0004](../adr/0004-synthetic-data-only.md)) | Synthea bulk load |
| Interop | FHIR R4 `Patient` export | Encounter, Observation, MedicationRequest |
| Schema | Alembic migrations, `alembic check` in tests | — |
| Concurrency | Row locks (practitioner; beds in ID order), partial unique indexes, advisory lock on audit chain | Exclusion constraint for patient overlaps |

## Evaluation

Three versions were compared on 23 December 2026: the monolith, the monolith with background
audit (the control), and the microservices. [All tables](../../loadtests/results/20261223-063500-comparison.md)
and [how to repeat it](../../loadtests/README.md#repeating-the-comparison).

| Experiment | Metric | Status |
|---|---|---|
| Mixed hospital day, stepped load | p50/p95 latency, throughput, errors | Done: [ADR-0012](../adr/0012-microservices-decomposition.md#evidence), [ADR-0013](../adr/0013-asynchronous-audit.md#evidence) |
| Resource cost at equal load | CPU, memory (`docker stats`) | Done: the same ADRs |
| Audit and invoice delay | seconds from the action to the entry or invoice | Done: [ADR-0013](../adr/0013-asynchronous-audit.md#evidence) |
| Service failure | failed requests, lost events, time to catch up | Done for Patients and the two workers, clean stops only: [ADR-0012](../adr/0012-microservices-decomposition.md#stopping-one-service) |
| Mass-casualty admissions | error rate under burst load | Not done |
| Change effort | files and lines, processes to update, damage in the wrong order | Done for three small features: [ADR-0014](../adr/0014-change-effort.md) |
