# Phase 2 design: the same hospital system as microservices

- **Status:** Draft for approval (builder-checked; control variant added)
- **Date:** 2026-12-20
- **Builds on:** Phase 1 (modular monolith, `main` at `4a99ac7`), ADR-0001, ADR-0003, ADR-0011

## 1. Intent

The project answers one research question:

> How does a modular monolith compare with a microservices decomposition of the same
> hospital information system in latency, throughput, fault isolation, resource cost
> and the effort needed to change it?

Phase 1 built and measured the monolith. Phase 2 builds the microservices version
**from the same domain code**, so that the only thing that differs is how the modules
are deployed and how they talk to each other. Then both versions are measured the same
way, on the same machine, with the same budget.

The result has to be defensible in front of a master's admissions panel: every
difference in the numbers should be traceable to an architectural decision, and every
threat to the comparison's fairness should be written down.

## 2. Goals

1. Five services (Patients, Scheduling, Admissions, Billing, Audit), each a small FastAPI
   app built from the existing module code, each with its own database.
2. Events travel through **RabbitMQ**, written first to a **transactional outbox** in the
   publishing service's own database, so an event is never lost and never sent for a
   change that was rolled back.
3. The three synchronous checks between modules become **HTTP calls** with short timeouts.
4. A **gateway** on one port routes by path, so the Locust file runs against both versions
   unchanged.
5. **Both versions run in Docker Compose with the same CPU and memory budget**, and the
   monolith is re-measured in Docker so both sets of numbers come from the same environment.
6. New measurements that only make sense once things are asynchronous:
   - **audit lag**: time from an action to its audit entry being chained;
   - **invoice lag**: time from a discharge to its invoice existing;
   - **fault isolation**: what still works when one service is stopped.
7. A **control variant**: the same monolith with the audit chain written in the background,
   so the results can separate the effect of splitting the system from the effect of
   moving audit out of the request (§7.9).
8. Built in stages, with the tests passing after each one.

## 3. Non-goals

- Kubernetes, service meshes, autoscaling, multiple machines.
- Kafka or any broker other than RabbitMQ.
- A user interface.
- One PostgreSQL *server* per service: services get separate databases and database users
  on one shared server (see §10, threats to validity).
- Distributed tracing and dashboards (Phase 3, observability).
- New hospital features.

## 4. Anti-goals: what would make this a failure even if it works

- **A fake split**: services that share tables, or read each other's databases.
- **Different code**: rewriting domain logic for the microservices version, so the
  comparison measures a rewrite rather than an architecture.
- **An unfair budget**: giving the microservices more CPU or memory than the monolith
  (or vice versa) without saying so.
- **Hidden behaviour changes**: anything the user of the API would notice that changes
  between versions must be listed (§7.5) and explained, not discovered later.

## 5. Constraints

- **Machine:** one Windows 11 laptop, 4 cores / 8 threads, 15.7 GB RAM. Locust runs on the
  host, outside Docker, and competes for the same CPU.
- **Docker memory** is currently 1.9 GB, and Keycloak alone uses about 700 MB. The stack
  needs about **6 GB**. The user raises this in Docker Desktop (Settings → Resources),
  or in `%USERPROFILE%\.wslconfig` if Docker runs on WSL 2. This is a precondition for
  stage 1.
- **Same stack as Phase 1:** Python 3.13, FastAPI, SQLAlchemy 2 (sync), PostgreSQL 17,
  Keycloak 26.4, pytest, ruff, Alembic, Locust.
- **Synthetic data only** (ADR-0004). Both versions are loaded with the same Synthea
  population: 1,000 patients and 821 practitioners.
- The architecture test keeps working: a service may import only its own module and
  `hms.shared`.

## 6. Approaches considered

| Approach | What it means | Trade-off | Verdict |
|---|---|---|---|
| **A. Same code, new wiring (chosen)** | Each service imports its existing module; only the event bus, the `public.py` calls and the entry point change | Fair comparison and small change effort; the services stay Python and share `hms.shared` | **Chosen**: it isolates the architectural variable |
| B. Separate repositories per service | Copy each module into its own repo | Realistic team setup, but duplicates shared code and makes the change-effort metric meaningless across 6 repos | Rejected |
| C. Rewrite services idiomatically (async, separate models) | Each service designed fresh | Measures a rewrite, not an architecture (anti-goal) | Rejected |

For running the stack, **Docker Compose with equal limits** was chosen over running the
services directly on Windows (the user's decision): it makes per-service resource figures
exact and keeps both versions in the same environment, at the cost of raising Docker's
memory.

## 7. Design

### 7.1 Containers

```mermaid
flowchart LR
    L[Locust on host] --> G[gateway :8000<br/>nginx, routes by path]
    G --> P[patients] & S[scheduling] & A[admissions] & B[billing] & AU[audit]
    A -- patient exists? --> P
    A -- practitioner exists? --> S
    S -- patient exists? --> P
    P & S & A & B -- outbox → events --> R[(RabbitMQ)]
    R -- all events --> AU
    R -- admission events --> B
    P & S & A & B & AU --> DB[(PostgreSQL<br/>one database per service)]
    P & S & A & B & AU -. JWKS .-> K[Keycloak]
```

| Container | Built from | Routes (via gateway) |
|---|---|---|
| `patients` | `hms.modules.patients` | `/patients…`, FHIR export |
| `scheduling` | `hms.modules.scheduling` | `/practitioners…`, `/appointments…` |
| `admissions` | `hms.modules.admissions` | `/admissions…`, `/wards…`, `/beds…` |
| `billing` | `hms.modules.billing` | `/billing…`, tariffs; runs the midnight census |
| `audit` | `hms.modules.audit` | `/audit…` (trail and chain verification) |
| `gateway` | nginx | all of the above on port 8000 |
| `rabbitmq` | `rabbitmq:4-management-alpine` | — |
| `db`, `keycloak` | as Phase 1 | — |

All services use **one image** (the `hms` package) with a different entry point, e.g.
`uvicorn hms.services.billing:create_app --factory`. Each service's entry point:
builds the database for its own `HMS_DATABASE_URL`, mounts only its module's router,
wires an **outbox bus** instead of the in-process bus, and starts its relay and
consumers.

The monolith runs in the same Compose file under a profile (`--profile monolith`), from
the same image, with `uvicorn hms.main:create_app`, so both versions are built from one
commit.

### 7.2 Events: outbox, relay, consumers

- **Publishing:** `OutboxBus.publish(event, session)` inserts the event into the service's
  `outbox` table in the same transaction as the change. Nothing is sent yet. Domain code
  doesn't change: services already call `self.bus.publish(event, session)`.
- **Relay:** a background loop in each service reads unsent outbox rows in order
  (`FOR UPDATE SKIP LOCKED`), publishes them to a topic exchange `hms.events` with the
  routing key `<service>.<EventName>`, waits for broker confirmation, then marks them sent.
  It must wake quickly after a commit (PostgreSQL `LISTEN/NOTIFY` or a short poll, e.g.
  50 ms): the relay delay is part of the audit-lag and invoice-lag measurements.
- **Delivery is at-least-once.** Every consumer must be idempotent by `event_id`. Billing's
  inbox and Audit's `record_event` already are (Phase 1).
- **Consumers** use a durable queue per consuming service (`audit.all` bound to `#`,
  `billing.admissions` bound to the four admission events). A message is acknowledged only
  after the consumer's transaction commits. A message that keeps failing goes to a
  dead-letter queue after a small number of retries, rather than blocking the queue.
- **Event schema:** events are serialised as JSON with the existing envelope
  (`event_id`, `occurred_at`, `actor`, `name`) plus `payload()`. A registry maps names back
  to the event dataclasses, which stay the contract between services.

### 7.3 Synchronous checks become HTTP

The three `public.py` calls become HTTP clients with the same function signatures:

| Caller | Call | New endpoint |
|---|---|---|
| Admissions, Scheduling | `patients.patient_exists(id)` | `GET /internal/patients/{id}/exists` on `patients` |
| Admissions | `scheduling.practitioner_exists(id)` | `GET /internal/practitioners/{id}/exists` on `scheduling` |

- Timeout about 2 s. A timeout or connection error raises `ServiceUnavailableError`, so the
  client gets **503 with `Retry-After`**, never a hang.
- `/internal/…` routes are reachable only on the Compose network, not through the gateway.
  Calls forward the caller's bearer token, so the callee still checks it.
- No retries inside a request and no circuit breaker in the first version: the fault test
  should show the raw coupling. (A local replica of patient ids, kept up to date from
  `PatientRegistered` events, is the natural follow-up experiment, see §11.)

### 7.4 Audit

This is the biggest architectural change, so it gets its own ADR.

- **Monolith (Phase 1):** each action and its audit entry commit together; the hash chain
  is extended inside the request, behind a lock. Measured ceiling: about 57 audited
  requests per second.
- **Microservices:** each action commits with its event in the outbox. The Audit service
  consumes every event and extends the hash chain, one entry at a time, in arrival order.
- **What stays guaranteed:** no committed action without an audit entry, *eventually*
  (the outbox can't lose it); the chain is still tamper-evident and verifiable.
- **What changes:** the entry appears shortly *after* the action (measured as audit lag),
  and the chain's order is the order events reached Audit, not the order they happened.
  Each entry keeps its original `occurred_at`.
- **Record views:** `GET /patients/{id}` publishes `PatientRecordViewed` to the outbox, so a
  read still writes one row, but no longer waits for the chain.
- **One chain writer:** the Audit service runs a single consumer for `audit.all`, so entries
  are chained one at a time without contention. It keeps the advisory lock as a safety net
  in case a second consumer is ever started. *(Builder-check call.)*

### 7.5 Behaviour that changes, and why

| Behaviour | Monolith | Microservices | Reason |
|---|---|---|---|
| Audit entry exists when the response returns | Yes | No, within the audit lag | Asynchronous audit (§7.4) |
| Admission to a ward with no tariff | Rejected (422), nothing saved | Admission saved; Billing's message goes to the dead-letter queue and is reported | Billing can no longer veto another service's transaction |
| Invoice exists when discharge returns | Yes | No, within the invoice lag | Asynchronous saga |
| Patients service down: admission, booking | n/a (one process) | 503, nothing saved | HTTP coupling (§7.3) |
| Billing or Audit down: admission, booking, record view | n/a | Still work; events wait in the outbox or queue | The point of the decoupling |

The API tests that assert immediate invoices or audit entries get an "eventually" helper
(poll with a timeout) when run against the microservices stack.

### 7.6 Databases and migrations

- One PostgreSQL server; databases `hms_patients`, `hms_scheduling`, `hms_admissions`,
  `hms_billing`, `hms_audit`, each with its own database user that can reach only that
  database. Plus `hms` for the monolith.
- Each service migrates only its own tables (plus `outbox`, and the billing inbox where
  relevant), with its own Alembic version table. The monolith keeps its existing history.
- The append-only audit trigger moves with the audit tables.

### 7.7 Equal budget

- The same Compose limits for the parts both versions share: PostgreSQL and Keycloak.
- The **application tier** gets one budget, the same for both versions. For the monolith
  that's one container (4 uvicorn workers). For the microservices, the five services
  **plus RabbitMQ and the gateway** must fit in that same budget: they're the price of the
  architecture, so they're counted against it.
- Proposed starting numbers, tuned in stage 1 before any measurement: app tier 3 CPUs and
  2 GB; PostgreSQL 1 CPU and 1 GB; Keycloak 1 CPU and 1 GB. The final numbers are recorded
  with every result.
- `docker stats` is sampled every second during each run, per container, so resource
  cost is reported per service.

### 7.8 Measurements

Each run uses the Phase 1 runner (`loadtests/run_baseline.py`) and Locust file unchanged,
against the gateway. Additions:

- **Per-container CPU and memory** from `docker stats`.
- **Audit lag and invoice lag:** a small probe during each step, plus timestamps from the
  databases (`occurred_at` against the audit entry's and invoice's `created_at`); p50/p95.
- **Fault isolation script:** under a steady 50-staff load, stop one service for 60 s
  (Billing, then Audit, then Patients), then start it again. Report: error rate per
  endpoint while it's down, whether the backlog drains after restart, how long that takes,
  and that no events were lost (audit entry count and chain check afterwards).
- **The monolith** gets the same stepped-load runs in Docker. It has no separate parts
  to stop, so for fault isolation its result is stated, not measured: one process and
  one failure domain, where a fault in billing code (for example a missing tariff) rolls
  back the admission itself.

### 7.9 The control: monolith with background audit

Three versions are measured, all from one commit and one image:

| Version | Deployment | Audit |
|---|---|---|
| **M-sync** (Phase 1) | Monolith | Chain extended inside the request |
| **M-async** (control) | Monolith | Outbox in the request; a background consumer extends the chain |
| **MS** | Microservices | Outbox in each service; the Audit service extends the chain |

- M-async is the monolith with one setting changed (`HMS_AUDIT_MODE=async`, default `sync`):
  the audit handler on the in-process bus writes to the outbox instead of the chain, and
  the same relay and Audit consumer used by the microservices (§7.2) run inside the
  monolith's container, through the same RabbitMQ.
  Every other handler (Billing's saga) stays synchronous, so only the audit strategy
  changes.
- RabbitMQ counts against M-async's app-tier budget, as it does for MS.
- Reading the results: **M-sync → M-async** is the effect of the audit strategy;
  **M-async → MS** is the effect of splitting the system. Each gets its own paragraph in
  the write-up.

## 8. Stages

Each stage ends with ruff clean, the Phase 1 suites passing, and a commit.

1. **Containerise the monolith and re-baseline in Docker.** Dockerfile, Compose profile,
   resource limits, `docker stats` sampling. Precondition: Docker memory raised.
2. **Outbox library** in `hms.shared`: outbox table, `OutboxBus`, relay, consumer base,
   event serialisation registry. Tested against RabbitMQ in Compose.
3. **Service entry points and databases:** `hms.services.*`, per-service migrations,
   per-service database users, the architecture-test rule for services.
4. **HTTP checks:** internal endpoints and clients for the three `public.py` calls.
5. **Gateway and Compose profile** `microservices`; the Synthea data loaded into both
   versions.
6. **End-to-end tests** against the running microservices stack, with the "eventually"
   helper, covering every Phase 1 API behaviour plus §7.5.
7. **The control:** `HMS_AUDIT_MODE=async` for the monolith, reusing stage 2's outbox,
   relay and consumer; the Phase 1 suites pass in both modes (with the "eventually"
   helper for audit assertions in async mode).
8. **Measure:** stepped load (10…200 staff) on all three versions, lags, fault isolation.
9. **Write up:** ADR-0012 (microservices decomposition), ADR-0013 (asynchronous audit),
   results in `loadtests/results/`, README and overview updated.

## 9. Decided, and by whom

| Decision | By |
|---|---|
| Microservices with outbox and broker, then the same load test | User (the research plan) |
| Both versions in Docker with the same budget | User |
| One repo, same domain code, one image | Claude, accepted by the user |
| RabbitMQ; nginx gateway; HTTP checks without retries | Claude, accepted by the user |
| Asynchronous audit in the microservices version | Claude, accepted by the user |
| Broker and gateway count against the microservices' budget | Claude (§7.7) |
| Starting resource numbers | Claude, to be tuned in stage 1 |
| Add the monolith-with-background-audit control (M-async) | User |

## 10. Threats to validity

- One machine: Locust, Docker and every container compete for 4 cores.
- One PostgreSQL server for all services: a real deployment would separate them, which
  would help fault isolation and hurt cost.
- Docker on Windows (WSL 2 or Hyper-V) adds virtualised networking that a Linux server
  wouldn't have, for both versions.
- The microservices version changes *two* things at once: the deployment and the audit
  strategy. The M-async control (§7.9) separates them.
- Synthea's population is US-shaped, and the traffic mix is a model, not a measured
  hospital day.

## 11. Left open for later (not part of this phase unless decided)

- A local replica of patient ids in Admissions and Scheduling instead of HTTP checks.
- Retries and circuit breakers on the HTTP checks.

## 12. Left to the builder

- Relay wake-up mechanism (`LISTEN/NOTIFY` or short polling), as long as its delay is
  measured.
- RabbitMQ client library and threading model (in-process background threads or a
  separate worker process per service), as long as delivery is at-least-once and the
  resource cost lands inside the app-tier budget.
- Retry count and back-off before dead-lettering.
- How the Synthea importer loads the microservices version (its HTTP API, or the
  service layer of each service), as long as both versions get the same data.
- Exact `docker stats` sampling and lag-probe implementation.
- The gateway's route table, derived from each service's OpenAPI paths.
