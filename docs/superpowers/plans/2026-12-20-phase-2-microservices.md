# Phase 2 (microservices and the async-audit control): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the same hospital domain code as three measurable versions: M-sync (Phase 1
monolith), M-async (monolith with background audit) and MS (five services over RabbitMQ).
All three run in Docker with equal budgets and are measured with the Phase 1 load test plus
lag and fault-isolation probes.

**Architecture:** One image (`hms` package), many entry points. Domain modules are
untouched except where the spec forces it:
- the bus gains a transactional outbox writer, a relay and consumers;
- the three `public.py` checks go through a `Directory` port that is local in the monolith
  and HTTP in MS;
- each service gets its own database and baseline migration.

nginx fronts every version on one port.

**Tech Stack:**
- Already used: Python 3.13, FastAPI, SQLAlchemy 2 (sync), psycopg 3, Alembic,
  PostgreSQL 17, Keycloak 26.4, pytest, ruff, Locust.
- New: `pika` (RabbitMQ), `httpx` (internal calls), `rabbitmq:4-management-alpine`,
  `nginx:1.27-alpine`, Docker Compose profiles.

**Spec:** `docs/superpowers/specs/2026-12-20-phase-2-microservices-design.md`

## Global Constraints

- **Precondition, done by the user:** Docker Desktop memory raised to about 6 GB
  (Settings → Resources). Task 1 checks `docker info` reports ≥ 5.5 GB before anything
  else.
- **One budget for every version's application tier:** 3 CPUs and 2048 MB, enforced by
  a test. "Application tier" is everything except `db` and `keycloak`. PostgreSQL gets
  1 CPU / 1024 MB and Keycloak 1 CPU / 1024 MB, in every profile.
- **RabbitMQ and the gateway** count against the application-tier budget.
- **No service reads another service's database.** Each service has its own database
  and its own database user.
- **Domain logic isn't rewritten.** Changes inside `hms/modules/*` are limited to:
  - taking a `Directory` instead of importing `public` (Task 8);
  - the `recorded_at` audit column (Task 6);
  - internal existence endpoints (Task 8).
- **Ports:** the gateway listens on **127.0.0.1:8100** for every version. (The spec said
  8000; 8000 is the user's `--reload` dev server, and ADR-0011 records what happens when
  two servers share a port.)
- **Keycloak issuer** stays `http://127.0.0.1:8080/realms/hms` (set with `KC_HOSTNAME`),
  so tokens from the host validate inside containers. Containers fetch JWKS from
  `http://keycloak:8080/...` via `HMS_OIDC_JWKS_URL`.
- **Events are delivered at least once.** Every consumer is idempotent by `event_id`.
- **Every stage ends** with ruff clean, the SQLite suite and the PostgreSQL suite passing,
  and a commit on `feature/phase-2-design` (rename to `feature/phase-2` at Task 1).
- **Synthetic data only.** Every version is loaded with the same Synthea output
  (the folder in `SYNTHEA_DIR`, by default `./output/fhir`; seed 42): 1,000 patients, 821 practitioners.

## Review Focus

1. **Two relays in one service** (one per uvicorn worker) must not publish one service's
   events out of order or twice in parallel. One relay per database holds a leader lock,
   and the others idle. Test in Task 4.
2. **RabbitMQ is down or restarts while requests are served.** Writes still succeed, the
   outbox grows, and the relay reconnects and drains it without losing a row. Test in
   Task 4.
3. **The same event is delivered twice** (relay crashed after publishing, before marking
   it sent). This must give one audit entry and one billing account. Test in Task 5.
4. **A poison message** (unknown event name, or Billing's missing tariff) goes to the
   dead-letter queue after 3 attempts, and the messages behind it are still processed.
   Test in Task 5.
5. **A callee is down or hangs** (Patients stopped). Admissions and bookings answer 503
   with `Retry-After` within 3 s, and nothing is saved. Test in Task 8.

---

### Task 1: Run the monolith in Docker behind the gateway, with the budget enforced

**Files:**
- Create: `Dockerfile`, `.dockerignore`, `docker/gateway/m.conf`, `tests/test_compose_budget.py`
- Modify:
  - `compose.yaml`: profiles `m-sync`; `KC_HOSTNAME`; limits on `db` and `keycloak`;
    the `hms_mono` database.
  - `docker/postgres/init/`: add `02-databases.sql`.
  - `src/hms/config.py`: `oidc_jwks_url` becomes a field with a derived default.
  - `pyproject.toml`: move `httpx` to the main dependencies; add `pika>=1.3`.

**Interfaces:**
- Produces:
  - Image `hms:dev`. Its default command runs uvicorn with `hms.main:create_app` and
    4 workers, unless overridden.
  - Compose service `monolith` (profiles `m-sync`, `m-async`).
  - Compose service `gateway` (all profiles), with `127.0.0.1:8100:80`.
  - `Settings.oidc_jwks_url: str`. When unset, it is
    `f"{oidc_issuer}/protocol/openid-connect/certs"`.
  - `tests/test_compose_budget.py::app_tier(profile: str) -> tuple[float, int]`,
    returning CPUs and MB.

- [ ] **Step 1: Write the failing budget test**

```python
@pytest.mark.parametrize("profile", ["m-sync", "m-async", "ms"])
def test_application_tier_budget_is_equal(profile):
    services = services_in(profile)  # parsed from compose.yaml, excluding db and keycloak
    if not services:
        pytest.skip(f"profile {profile} not defined yet")
    assert app_tier(profile) == (3.0, 2048)

def test_shared_infrastructure_limits():
    assert limits("db") == (1.0, 1024) and limits("keycloak") == (1.0, 1024)
```

Limits are read from each service's `deploy.resources.limits` (`cpus`, `memory`). Memory
is given in `M` units.

- [ ] **Step 2: Run it.** `pytest tests/test_compose_budget.py -v`. Expected: FAIL (no limits yet).
- [ ] **Step 3: Write `Dockerfile` and the `m-sync` profile.**
  - Base `python:3.13-slim`; `pip install .`; non-root user.
  - `docker/gateway/m.conf` proxies `/` to `monolith:8000`.
  - `monolith`: 2.8 CPUs, 1984M. `gateway`: 0.2 CPUs, 64M.
  - `HMS_DATABASE_URL` points at `hms_mono`.
  - `02-databases.sql` creates `hms_mono`. It also creates `hms_patients`,
    `hms_scheduling`, `hms_admissions`, `hms_billing` and `hms_audit`, each with an
    owner role of the same name and password `<name>_local_dev`, and runs `REVOKE CONNECT`
    on each from `PUBLIC`.
  - The init scripts run only on an empty volume. Document
    `docker compose down -v` in the task's commit message.
- [ ] **Step 4: Run it.**
  1. Check `docker info --format '{{.MemTotal}}'` reports ≥ 5.5 GB. If not, stop and ask
     the user.
  2. `docker compose --profile m-sync up -d --build`.
  3. Run Alembic against `hms_mono`.
  4. `curl http://127.0.0.1:8100/health` returns `{"status":"ok"}`.
  5. A Keycloak password-grant token for `reception.rita` gets 200 from
     `GET /patients?q=a` via 8100.
  6. The budget tests pass for `m-sync`.
- [ ] **Step 5: Commit.** "Run the monolith in Docker behind a gateway with a fixed budget".

### Task 2: Per-container resource sampling and a data loader for every version

**Files:**
- Modify:
  - `loadtests/run_baseline.py`: add `--docker-stats`, per-container CPU and memory in
    `summary.md` and `summary.json`.
  - `src/hms/tools/synthea_import.py`: add `--only patients|practitioners`.
- Create:
  - `loadtests/prepare_stack.py`: recreate a version's databases, migrate, import.
  - `tests/test_run_baseline.py`

**Interfaces:**
- Produces:
  - `run_baseline.parse_docker_stats(line: str) -> tuple[str, float, float]`, returning
    the container name, CPU % and memory in MB from `docker stats --no-stream --format json`.
  - `run_baseline.summarise_containers(samples) -> dict[str, dict[str, float]]`, with keys
    `cpu_mean`, `cpu_max`, `mem_max_mb`.
  - `prepare_stack.py --version {m-sync,m-async,ms}`.

- [ ] **Step 1: Write the failing tests:**
  - `test_parses_docker_stats_json`: a line with `"CPUPerc":"123.45%"` and
    `"MemUsage":"512.3MiB / 1.9GiB"` gives `("hms-monolith-1", 123.45, 512.3)`. Also
    check `GiB` input.
  - `test_summarises_per_container`: means and maxima over three samples.
  - In `tests/test_synthea_import.py`, `test_only_practitioners_skips_patients`, using the
    existing fixture bundle: `report.patients_imported == 0` and practitioners imported
    > 0.
- [ ] **Step 2: Run them.** They fail.
- [ ] **Step 3: Implement** the sampler (a background thread running `docker stats` each
  second while a step runs) and `--only`. Then write `prepare_stack.py`:
  - drop and create the version's databases;
  - run migrations (Task 9 adds per-service ones; until then, only `m-*`);
  - run the importer inside the running container
    (`docker compose exec ... python -m hms.tools.synthea_import /synthea --only ...`),
    with the Synthea folder mounted read-only at `/synthea`.
- [ ] **Step 4: Run them.** They pass. `prepare_stack.py --version m-sync` reports
  1,000 patients and 821 practitioners.
- [ ] **Step 5: Re-baseline M-sync in Docker.** Run
  `run_baseline.py --host http://127.0.0.1:8100 --docker-stats --label "M-sync in Docker" --steps 10,25,50,100,200`
  in the background. Rename the result folder `<timestamp>-m-sync`.
- [ ] **Step 6: Commit,** including the results folder.

### Task 3: Event serialisation and delivery without catch-alls

**Files:**
- Create: `src/hms/shared/event_codec.py`, `tests/test_event_codec.py`
- Modify:
  - `src/hms/shared/events.py`: add `EventBus.deliver`.
  - Each module's `events.py`: register its event classes.

**Interfaces:**
- Produces:
  - `event_codec.register(*classes: type[DomainEvent]) -> None`
  - `event_codec.encode(event: DomainEvent) -> bytes`: JSON
    `{"event_id","occurred_at","actor","name","payload"}`, with UTC ISO datetimes.
  - `event_codec.decode(body: bytes) -> DomainEvent`. Raises `UnknownEventError` for an
    unregistered name.
  - `event_codec.routing_key(service: str, event: DomainEvent) -> str`, returning
    `f"{service}.{event.name}"`.
  - `EventBus.deliver(event, session) -> None`: runs the type-specific handlers only,
    never the catch-alls. Consumers use it so a consumed event isn't written to the
    consumer's own outbox again.

- [ ] **Step 1: Write the failing tests:**
  - `test_every_event_round_trips`: one instance of each of the 13 event classes, with
    datetimes, optional `None` fields and ints. `decode(encode(e)) == e`.
  - `test_unknown_event_name_raises`
  - `test_deliver_skips_catch_all_handlers`
- [ ] **Step 2: Run them.** They fail.
- [ ] **Step 3: Implement.** Use the dataclass field types to restore datetimes
  (`typing.get_type_hints`).
- [ ] **Step 4: Run them.** They pass, and both suites are green.
- [ ] **Step 5: Commit.**

### Task 4: The outbox and its relay

**Files:**
- Create:
  - `src/hms/shared/outbox.py`
  - `src/hms/shared/relay.py`
  - `migrations/versions/<rev>_outbox.py` (monolith)
  - `tests/test_outbox.py`
  - `tests/test_relay.py`
- Modify:
  - `compose.yaml`: service `rabbitmq` (all profiles; 0.3 CPUs, 384M; adjust `monolith`
    so the budget test stays at 3.0/2048).
  - `src/hms/config.py`
  - `tests/conftest.py`: fixture `rabbitmq_url`, skipping unless `HMS_TEST_RABBITMQ_URL`
    is set.

**Interfaces:**
- Consumes: `event_codec.encode`, `routing_key` (Task 3).
- Produces:
  - Model `OutboxMessage` (table `outbox`): `id` bigint PK, `event_id` unique,
    `routing_key`, `body` bytea, `created_at`, `sent_at` nullable. Partial index on
    `id WHERE sent_at IS NULL`.
  - `OutboxWriter(service: str)`, callable as a catch-all handler: `(event, session) -> None`.
  - `Relay(database: Database, rabbitmq_url: str, *, poll_interval_ms: int = 50, batch: int = 100)`,
    with `.start()`, `.stop()` and `.drain_once() -> int`, which returns how many it sent.
  - `relay.EXCHANGE = "hms.events"` (topic, durable) and `relay.DEAD_EXCHANGE = "hms.dead"`.
  - Settings: `rabbitmq_url: str = "amqp://hms:hms_local_dev@127.0.0.1:5672/"`,
    `outbox_poll_interval_ms: int = 50`.

- [ ] **Step 1: Write the failing tests:**
  - `test_outbox_row_commits_with_the_change` (SQLite and PostgreSQL): a registration with
    `OutboxWriter` subscribed writes exactly one row.
  - `test_outbox_row_rolls_back_with_the_change`: no row when the handler after it raises.
  - `test_relay_publishes_in_id_order_and_marks_sent` (RabbitMQ): 5 events; a test queue
    bound to `#` receives them in id order; every `sent_at` is set.
  - `test_only_one_relay_per_database_publishes` (Review Focus 1). Two `Relay`s on the same
    database, 50 events: each is received once, in order. The relay holds
    `pg_try_advisory_lock(hashtext('hms.relay'))` on a dedicated connection, and the one
    without it sleeps.
  - `test_relay_survives_broker_outage` (Review Focus 2). Point the relay at a closed port,
    write 3 events, and check `drain_once()` returns 0 without raising and the rows stay
    unsent. Then point it at the real broker: `drain_once() == 3`.
- [ ] **Step 2: Run them.** They fail.
- [ ] **Step 3: Implement.**
  - `drain_once` reads unsent rows `ORDER BY id FOR UPDATE SKIP LOCKED LIMIT batch`.
  - It publishes with `pika` publisher confirms and `delivery_mode=2`, and marks rows sent
    in the same transaction after confirmation.
  - The background thread loops `drain_once` and sleeps `poll_interval_ms` when nothing
    was sent.
  - Connection errors are logged and retried with back-off capped at 2 s.
- [ ] **Step 4: Run them.** They pass with `HMS_TEST_RABBITMQ_URL` set against the Compose
  broker (port `127.0.0.1:5672` published for tests). Both suites are green.
- [ ] **Step 5: Commit.**

### Task 5: Consumers with retries and a dead-letter queue

**Files:**
- Create: `src/hms/shared/consumer.py`, `tests/test_consumer.py`

**Interfaces:**
- Consumes: `event_codec.decode`, `relay.EXCHANGE` / `DEAD_EXCHANGE`.
- Produces:
  - `Consumer(database: Database, rabbitmq_url: str, *, queue: str, bindings: list[str], handler: Callable[[DomainEvent, Session], None], prefetch: int = 1, attempts: int = 3)`,
    with `.run_forever()` and `.process(body: bytes) -> bool`. `process` returns
    `False` when the message was dead-lettered.
  - Each queue is declared durable with `x-dead-letter-exchange=hms.dead`. A queue
    `<queue>.dead` is bound to `hms.dead`.
  - A message is acknowledged only after the handler's transaction commits.

- [ ] **Step 1: Write the failing tests:**
  - `test_same_event_twice_gives_one_audit_entry` (Review Focus 3). Use
    `handler=audit.record_event`: `process` the same body twice, and the database has one
    `audit_log` row.
  - `test_same_admission_twice_gives_one_billing_account`. Use a billing handler built
    from `BillingSaga(...).register()` on a fresh `EventBus`, with `bus.deliver` as the
    handler.
  - `test_unknown_event_is_dead_lettered_and_the_queue_continues` (Review Focus 4,
    RabbitMQ). Publish an unknown event, then a valid one: the first ends up in
    `<queue>.dead` and the second is processed.
  - `test_handler_failure_retries_then_dead_letters`: a handler raising twice then
    succeeding is processed. One always raising is dead-lettered after 3 attempts.
- [ ] **Step 2: Run them.** They fail.
- [ ] **Step 3: Implement.** Retry inside `process` with a 0.2 s pause between attempts,
  then `basic_nack(requeue=False)`.
- [ ] **Step 4: Run them.** They pass, and both suites are green.
- [ ] **Step 5: Commit.**

### Task 6: M-async, the control

**Files:**
- Create:
  - `src/hms/worker.py`, the entry point `python -m hms.worker {audit|billing}`
  - `migrations/versions/<rev>_audit_recorded_at.py`
  - `tests/test_audit_async.py`
- Modify:
  - `src/hms/config.py`
  - `src/hms/main.py`: `create_event_bus`, plus the lifespan starts the relay.
  - `src/hms/modules/audit/models.py`
  - `tests/conftest.py`
  - `compose.yaml`: profile `m-async`, with `monolith` plus `audit-worker` and `rabbitmq`
    inside the 3.0/2048 budget.

**Interfaces:**
- Consumes: `OutboxWriter`, `Relay` (Task 4); `Consumer` (Task 5).
- Produces:
  - `Settings.audit_mode: Literal["sync", "async"] = "sync"`
  - `AuditEntry.recorded_at: datetime`: server time when the entry was chained. This
    is what audit lag is measured from.
  - `create_event_bus(settings)` in async mode subscribes `OutboxWriter("monolith")` as the
    catch-all instead of `audit.register`. Billing stays a synchronous subscriber.
  - The worker `audit` consumes queue `audit.all` (binding `#`, prefetch 1) with
    `handler=audit.record_event`.
  - Test helper `drain_outbox_into_audit(app) -> int`. It decodes unsent outbox rows,
    calls `record_event`, and marks them sent. It lets the in-process suites run in async
    mode without a broker.
  - `HMS_TEST_AUDIT_MODE=async` runs the whole existing suite in async mode. The suite's
    audit assertions call `drain_outbox_into_audit` first (it does nothing in sync mode).

- [ ] **Step 1: Write the failing tests:**
  - `test_async_mode_commits_the_action_without_an_audit_entry`: after
    `POST /patients`, `audit_log` has 0 rows and `outbox` has 1.
  - `test_draining_chains_it_and_the_chain_verifies`: after the drain, there is 1 entry,
    `GET /audit/verify` is valid, and `recorded_at >= occurred_at`.
  - `test_async_mode_admission_still_bills_synchronously`: the invoice exists right after
    discharge, before any drain.
- [ ] **Step 2: Run them.** They fail.
- [ ] **Step 3: Implement.** Update the existing audit assertions in the suite to call the
  drain helper; the number of such call sites will be small.
- [ ] **Step 4: Run every suite combination.** All green:
  - SQLite with sync audit;
  - SQLite with `HMS_TEST_AUDIT_MODE=async`;
  - PostgreSQL with sync audit;
  - PostgreSQL with async audit.
- [ ] **Step 5: Smoke test in Docker.** Run `docker compose --profile m-async up -d`, then
  `prepare_stack.py --version m-async`. Within 2 s of `POST /patients` via 8100, the entry
  appears in `GET /audit?subject_id=...`. The budget test passes for `m-async`.
- [ ] **Step 6: Commit.**

### Task 7: Service entry points

**Files:**
- Create:
  - `src/hms/services/__init__.py`
  - `src/hms/services/app.py`: shared factory
  - `src/hms/services/{patients,scheduling,admissions,billing,audit}.py`
  - `tests/test_services.py`
- Modify: `tests/test_architecture.py` (service rule)

**Interfaces:**
- Produces:
  - `services.app.create_service_app(name: str, routers: list[APIRouter], settings: Settings, token_verifier: TokenVerifier | None = None, extra_routers: list[APIRouter] = ()) -> FastAPI`.
    It uses the same database, error handlers, `/health`, lifespan and relay as the
    monolith. The bus is an `EventBus` whose only subscriber is
    `OutboxWriter(name)` as catch-all.
  - Each `hms.services.<name>.create_app(settings=None, token_verifier=None) -> FastAPI`.
  - Billing's service app has no local saga subscribers (they live in the billing
    worker). `hms.worker billing` consumes `billing.admissions`, bound to
    `admissions.PatientAdmitted`, `admissions.PatientTransferred`,
    `admissions.PatientDischarged` and `admissions.AdmissionCancelled`. Its handler is
    `bus.deliver` on a bus with `BillingSaga` registered and `OutboxWriter("billing")` as
    catch-all, so `InvoiceIssued` reaches Audit.

- [ ] **Step 1: Write the failing tests:**
  - `test_each_service_exposes_only_its_module_routes`: compare
    `app.openapi()["paths"]` per service with the monolith's paths, grouped by tag. Their
    union equals the monolith's paths except `/health`, and no two services share a path.
  - `test_services_import_only_their_module_and_shared`: an AST check on
    `hms/services/<name>.py` (allowed: `hms.modules.<name>.*`, `hms.shared.*`,
    `hms.config`, `hms.services.app`).
- [ ] **Step 2: Run them.** They fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them.** They pass, and both suites are green.
- [ ] **Step 5: Commit.**

### Task 8: The Directory port: local in the monolith, HTTP between services

**Files:**
- Create: `src/hms/shared/directory.py`, `src/hms/services/http_directory.py`, `tests/test_directory.py`
- Modify:
  - `src/hms/modules/admissions/{service,api}.py`
  - `src/hms/modules/scheduling/{service,api}.py`
  - `src/hms/modules/patients/api.py`, `src/hms/modules/scheduling/api.py`: internal
    routes
  - `src/hms/main.py`
  - `src/hms/services/app.py`
  - `src/hms/config.py`

**Interfaces:**
- Produces:
  - `directory.Directory`, a Protocol with
    `patient_exists(session: Session, patient_id: str) -> bool` and
    `practitioner_exists(session: Session, practitioner_id: str) -> bool`.
  - `directory.DirectoryDep`: a FastAPI dependency reading `request.app.state.directory`.
  - `AdmissionsService(session, bus, actor, directory)` and
    `SchedulingService(session, bus, actor, directory)` call `self.directory.*` instead of
    `public`.
  - `main.LocalDirectory` delegates to the `public.py` functions. Only the composition
    root imports `public`.
  - Internal routes, any authenticated role:
    - `GET /internal/patients/{id}/exists` on the patients router;
    - `GET /internal/practitioners/{id}/exists` on the scheduling router.
    Both return `{"exists": bool}`, are excluded from the OpenAPI schema, and are blocked
    at the gateway (Task 10).
  - `HttpDirectory(patients_url: str, scheduling_url: str, timeout_seconds: float, token: Callable[[], str])`.
    It forwards the caller's bearer token, read from a ContextVar set by the auth
    dependency. Any timeout, connection error or non-200 status raises
    `ServiceUnavailableError("The patients service is unavailable. Try again.")`.
  - Settings: `patients_url: str = "http://patients:8000"`,
    `scheduling_url: str = "http://scheduling:8000"`, `internal_timeout_seconds: float = 2.0`.

- [ ] **Step 1: Write the failing tests:**
  - `test_http_directory_answers_from_the_callee`, using `httpx.MockTransport`.
  - `test_unreachable_callee_gives_503_and_saves_nothing` (Review Focus 5). Build the
    admissions service app with `HttpDirectory` pointing at `http://127.0.0.1:9`; posting
    an admission gets 503 with `Retry-After: 1` in under 3 s, and `admissions` is empty.
  - `test_hanging_callee_times_out`: a `MockTransport` handler that raises
    `httpx.ReadTimeout`.
  - `test_monolith_behaviour_unchanged`: the existing admissions and scheduling tests pass
    unchanged.
- [ ] **Step 2: Run them.** They fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them.** They pass. Both suites are green, and the architecture test
  still passes.
- [ ] **Step 5: Commit.**

### Task 9: One database and one baseline migration per service

**Files:**
- Create:
  - `migrations_services/env.py`
  - `migrations_services/script.py.mako`
  - `migrations_services/<service>/versions/0001_baseline.py`, for each of the 5 services
  - `alembic_services.ini`
  - `tests/test_service_migrations.py`
- Modify: `loadtests/prepare_stack.py` (adds `--version ms`)

**Interfaces:**
- Produces:
  - `services.app.service_tables(name: str) -> set[str]`: tables mapped by classes in
    `hms.modules.<name>.models`, plus `outbox`.
  - `alembic -c alembic_services.ini -x service=<name> upgrade head`. It uses version
    table `alembic_version_<name>` and filters autogenerate by `service_tables`.
  - Each baseline carries the module's DDL from the monolith history, copied verbatim:
    check constraints from `b7c41e2d9f30`; partial unique indexes and row-lock-related
    indexes from `81cba898b97b` and `ac9106156dcc`; the append-only trigger for `audit`;
    and `audit_log.recorded_at`.

- [ ] **Step 1: Write the failing tests (PostgreSQL only):**
  - `test_each_service_database_has_exactly_its_tables`: after upgrade, the tables in
    `hms_test_<name>` equal `service_tables(name) | {f"alembic_version_{name}"}`.
  - `test_service_schema_matches_models`: Alembic `check` is clean per service.
  - `test_audit_trigger_blocks_updates_in_hms_audit`
  - `test_service_user_cannot_connect_to_another_service_database`: connecting as
    `hms_billing` to `hms_patients` raises.
- [ ] **Step 2: Run them.** They fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them.** They pass, and both suites are green.
- [ ] **Step 5: Commit.**

### Task 10: The MS stack in Compose

**Files:**
- Create: `docker/gateway/ms.conf`
- Modify: `compose.yaml` (profile `ms`), `loadtests/prepare_stack.py`

**Interfaces:**
- Produces:
  - **Profile `ms`:** `patients`, `scheduling`, `admissions`, `billing`, `audit` (1 uvicorn
    worker each; the relay runs in each), `billing-worker`, `audit-worker`, `rabbitmq`
    and `gateway`. Limits sum to 3.0 CPUs and 2048M. A starting split: patients 0.6/320M,
    scheduling 0.4/256M, admissions 0.5/320M, billing 0.3/224M, audit 0.3/224M,
    billing-worker 0.2/128M, audit-worker 0.2/128M, rabbitmq 0.3/384M, gateway 0.2/64M.
    Tune it after a dry run, keeping the sums.
  - **`ms.conf`:** routes by path prefix to each service, from the paths in Task 7's test,
    and returns 404 for `/internal/`.
  - **`prepare_stack.py --version ms`:** migrates the 5 service databases, imports patients
    into `patients` and practitioners into `scheduling`, then waits until
    `audit_log` has as many entries as the outboxes have rows.

- [ ] **Step 1:** Make the budget test pass for `ms` (it currently skips).
- [ ] **Step 2: Bring the stack up.**
  1. `docker compose --profile ms up -d --build` and `prepare_stack.py --version ms`.
  2. Check 1,000 patients via `GET /patients?q=` paging, the audit chain verifies through
     the gateway, and `GET /internal/patients/x/exists` via 8100 is 404.
  3. Run the Locust `prepare` hook against 8100 and check it succeeds.
- [ ] **Step 3: Commit.**

### Task 11: End-to-end suite for all three versions

**Files:**
- Create: `tests/e2e/conftest.py`, `tests/e2e/test_behaviour.py`, `tests/e2e/test_ms_only.py`

**Interfaces:**
- Produces:
  - The suite is skipped unless `HMS_E2E_BASE_URL` is set; `HMS_E2E_VERSION` is one of
    `m-sync`, `m-async`, `ms`.
  - Tokens come from Keycloak's password grant for the demo users, as in the Locust
    `Tokens` class (move that class to `loadtests/tokens.py` and import it in both places).
  - `eventually(fn, timeout=5.0, interval=0.1)`

- [ ] **Step 1: Write the tests.**
  - `test_behaviour.py`, for every version:
    - register → search → view; FHIR export;
    - book and cancel an appointment;
    - admit → transfer → discharge → invoice exists (wrapped in `eventually` unless the
      version is m-sync);
    - pay the invoice;
    - every action appears in `GET /audit?subject_id=` (with `eventually` for m-async and
      ms), and `/audit/verify` is valid.
  - `test_ms_only.py`, covering spec §7.5:
    - `test_ward_without_tariff_admits_and_dead_letters`: the admission is 201 and the
      `billing.admissions.dead` depth grows by 1 (RabbitMQ management API on
      `127.0.0.1:15672`).
    - `test_patients_down_gives_503`: `docker compose stop patients`, then admission and
      booking get 503 within 3 s; then `start` it.
    - `test_billing_down_admissions_continue_and_invoices_catch_up`: stop `billing-worker`,
      discharge, check there's no invoice, start the worker, and the invoice appears.
- [ ] **Step 2: Run the suite against each version.** Bring up the profile, run
  `prepare_stack.py`, then
  `HMS_E2E_BASE_URL=http://127.0.0.1:8100 HMS_E2E_VERSION=<v> pytest tests/e2e -v`.
  It passes for all three.
- [ ] **Step 3: Commit.**

### Task 12: Lag probe and fault-isolation runner

**Files:**
- Create: `loadtests/lag_probe.py`, `loadtests/fault_test.py`, `tests/test_lag_probe.py`
- Modify: `loadtests/run_baseline.py` (adds `--lag-probe`, and an audit-lag query after
  each step)

**Interfaces:**
- Produces:
  - `lag_probe.percentiles(samples: list[float]) -> dict[str, float]`, with keys `p50`,
    `p95`, `max`.
  - **Invoice lag probe:** a thread admitting and discharging a dedicated probe patient
    every 2 s, timing until the invoice appears.
  - **Audit lag:** after each step,
    `SELECT recorded_at - occurred_at FROM audit_log WHERE occurred_at BETWEEN step_start AND step_end`,
    via `docker compose exec db psql`.
  - **`fault_test.py --version v --service s`:** 50 staff; 60 s healthy, 60 s with `s`
    stopped, then started, 120 s recovery. It writes `fault_<s>.md` with:
    - failures per endpoint in each phase (from Locust's stats history);
    - backlog drain time (outbox unsent count and queue depths polled each second);
    - chain verification and an outbox-vs-audit count check at the end.

- [ ] **Step 1: Write the failing tests:** `test_percentiles` with known samples, and
  `test_fault_report_phases`, which builds the per-phase table from a small fixture
  stats-history CSV.
- [ ] **Step 2: Run them.** They fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them.** They pass. A 2-minute dry run of `fault_test.py` against `ms`
  produces a report.
- [ ] **Step 5: Commit.**

### Task 13: Measure all three versions and write it up

**Files:**
- Create:
  - `loadtests/results/<ts>-{m-sync,m-async,ms}/`
  - `loadtests/results/<ts>-faults-ms/`
  - `docs/adr/0012-microservices-decomposition.md`
  - `docs/adr/0013-asynchronous-audit.md`
- Modify: `loadtests/README.md`, `README.md`, `docs/architecture/overview.md`

- [ ] **Step 1: Measure each version, one at a time, nothing else running.** For each:
  1. `docker compose down -v`, then bring the profile up and run `prepare_stack.py`.
  2. Run `run_baseline.py --docker-stats --lag-probe --steps 10,25,50,100,200`.
  3. M-sync is re-run here too, so all three come from the same day and the same code.
- [ ] **Step 2: Run the fault tests.** For MS, run `fault_test.py` for `billing-worker`,
  `audit-worker` and `patients`.
- [ ] **Step 3: Write the ADRs.**
  - **ADR-0012** covers the decomposition, the budget rules and threats to validity
    (spec §10).
  - **ADR-0013** covers asynchronous audit: what's guaranteed and what changes (spec §7.4),
    plus the M-sync → M-async → MS reading of the results (spec §7.9), with a table per
    metric.
  - Every number in the text comes from a results folder.
- [ ] **Step 4: Update the docs.** Update the READMEs and the overview's evaluation plan.
  Ruff, both suites and the budget test pass.
- [ ] **Step 5: Commit.** Ask the user before merging or pushing.
