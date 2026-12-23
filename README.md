# Hospital Management System: an architecture study

A hospital information system built **twice**, as a modular monolith and as
microservices, to measure the trade-offs between the two on a realistic domain.

> **Research question:** How does a modular monolith compare with a
> microservices decomposition of the same hospital system in latency,
> throughput, fault isolation, resource cost and change effort?

⚠️ **Synthetic data only.** This system never stores real patient data ([ADR-0004](docs/adr/0004-synthetic-data-only.md)).

## Results in short

Three versions were measured on one laptop, with the same code, traffic model and hardware budget
(3 CPUs and 2 GB for the application). M-sync is the monolith. M-async is the monolith with its
audit log written in the background. MS is the microservices version.

| | M-sync | M-async | MS |
|---|---:|---:|---:|
| Requests per second, 50 staff | 43.3 | 42.8 | 42.0 |
| Requests per second, 200 staff | 115.3 | 107.8 | 68.8 |
| p95 at 50 staff | 40 ms | 37 ms | 64 ms |
| p95 at 200 staff | 1.4 s | 1.5 s | 2.9 s |
| Application CPU at 50 staff, % of one core | 47 | 71 | 88 |
| Application memory at 50 staff | 361 MB | 612 MB | 687 MB |

Medians of three runs. At 50 staff, the ranges of throughput and p95 overlap, so the versions
cannot be told apart there. At 200 staff, M-sync and M-async (115.3 and 107.8) cannot be told
apart either. Simulated staff wait for each answer, so a slow version also gets fewer requests:
at 200 staff, throughput and p95 are not independent.

- **Splitting the system** cost CPU and memory at 10 to 100 staff, and throughput from 100 staff
  on.
- **Background audit** gave the monolith no clear gain at the ceiling. At 200 staff, its audit log
  fell more than two minutes behind.
- **Fault isolation is real, but partial.** Stopping the billing or audit worker for a minute
  caused no failed request and lost no event. Stopping Patients made admissions and appointments
  fail too. Each fault was tested once.

These numbers describe this system on this laptop, not microservices in general. Read the details
and the limits in [ADR-0012](docs/adr/0012-microservices-decomposition.md) and
[ADR-0013](docs/adr/0013-asynchronous-audit.md), or see
[all tables](loadtests/results/20261223-063500-comparison.md).

## What's built

These are the modules of the monolith. The microservices run the same module code, one service
per module.

| Module | Features |
|---|---|
| **Patients** | Registration with MRN, duplicate detection, search, **HL7 FHIR R4** export |
| **Scheduling** | Practitioners, appointment booking, cancellation, double-booking prevention for doctors *and* patients, timezone-safe |
| **Admissions & Beds** | Wards with live bed census, admit / transfer / discharge / cancel-in-error, bed state machine with cleaning step, full bed-movement history |
| **Billing** | Event-driven **saga**: account on admission, bed days by midnight census, invoice on discharge, payments, **compensation** when an admission is cancelled |
| **Identity & Access** | **Keycloak** login (OpenID Connect, PKCE), six job roles with least-privilege access to every endpoint |
| **Audit** | Every change **and every record view** is logged with the verified user, in a **SHA-256 hash chain** that detects tampering |

Design properties, each backed by tests:

- **Module boundaries are enforced.** A test fails the build if one module imports another's internals ([ADR-0001](docs/adr/0001-modular-monolith-first.md)).
- **No change without an audit entry.** Business writes and audit entries share one transaction ([ADR-0003](docs/adr/0003-in-process-event-bus.md)).
- **No false success.** The transaction commits *before* the response is sent, so a failed commit can never reach the client as `201 Created`.
- **Safe under concurrency.** Ten simultaneous bookings for one slot give exactly one winner, and the audit chain stays intact under parallel writes ([ADR-0006](docs/adr/0006-postgresql-migrations-and-concurrency.md)). A bed can never hold two patients, and crossing transfers can't deadlock ([ADR-0007](docs/adr/0007-bed-management-state-machine.md)).
- **Every endpoint is protected.** A test calls every endpoint without a token and fails the build if one answers. Admins can't read patient records, and auditors see only the audit log ([ADR-0008](docs/adr/0008-keycloak-oidc-and-role-based-access.md)).
- **Billing can't double-charge.** Redelivered events are processed once, and concurrent payments can't overpay: a test showed that without the lock, 10 cashiers would all have succeeded ([ADR-0009](docs/adr/0009-billing-as-a-choreographed-saga.md)).
- **Load-tested, and a deadlock found and fixed.** At 200 simulated staff the first version stalled at 9.8 req/s; the fix serves 97 req/s with no failures ([ADR-0011](docs/adr/0011-commit-before-serialising-and-bounded-audit-waits.md)).
- **Append-only audit at the database level.** A PostgreSQL trigger rejects edits, and the hash chain catches anyone who disables it.

These describe the monolith. In the microservices version, the audit entry and the invoice follow
shortly after the change instead of sharing its transaction
([ADR-0013](docs/adr/0013-asynchronous-audit.md)).

## Quick start

Requires Python 3.12+ and Docker Desktop. Use a short project path such as `C:\projects\hms`
(long Windows paths break some compiled Python packages).

```powershell
# 1. Start PostgreSQL and Keycloak (first start of Keycloak takes ~30 s)
docker compose up -d

# 2. Install the app
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"

# 3. Create the tables
alembic upgrade head

# 4. Run the API
uvicorn hms.main:create_app --factory --reload
```

Open **http://127.0.0.1:8000/docs** for interactive API docs.

### Load synthetic patients (optional)

Generate patients with [Synthea](https://github.com/synthetichealth/synthea) (needs Java 17+), then import them.
Only records carrying Synthea's identifier are accepted ([ADR-0010](docs/adr/0010-synthea-import-through-the-service-layer.md)).

```powershell
java -jar synthea-with-dependencies.jar -p 1000 --exporter.fhir.export true
python -m hms.tools.synthea_import output\fhir
```

Run the first command in the project folder: it writes to `output\fhir`, which git ignores and
where the Docker stacks look too. If your files are somewhere else, put
`SYNTHEA_DIR=C:/synthea/output/fhir` with your own path in a `.env` file.

### Tests

```powershell
pytest                     # fast: in-memory SQLite, no Docker needed
ruff check .
```

Run the full suite, including race-condition tests and migrations, against PostgreSQL:

```powershell
$env:HMS_TEST_DATABASE_URL = "postgresql+psycopg://hms:hms_local_dev@127.0.0.1:5433/hms_test"
pytest
```

The end-to-end suite runs against a Docker stack that is already up, one version at a time
(`m-sync`, `m-async` or `ms`; build the images first with `docker compose --profile <version>
up -d --build`):

```powershell
python loadtests/prepare_stack.py --version ms   # resets that version's data, loads Synthea
$env:HMS_E2E_BASE_URL = "http://127.0.0.1:8100"
$env:HMS_E2E_VERSION = "ms"
pytest tests/e2e -v
```

Without `HMS_E2E_BASE_URL` these tests are skipped.

If RabbitMQ reports `PRECONDITION_FAILED` after an update, it still holds a queue from an older
version. Delete that queue once; [the load-test guide](loadtests/README.md#docker-stack) shows how.

### Database migrations

```powershell
alembic revision --autogenerate -m "describe the change"   # after changing models
alembic upgrade head
alembic check                                              # models and migrations in sync?
```

### Upgrading from Phase 1

Phase 2 needs a new package (`pika`), new databases and a new column, `recorded_at`, in the audit
log. Without the column, every audited request fails. Your data in `hms` is kept.

Stop the API, check out the Phase 2 code and work in the project folder. First check which database
`alembic` will change:

```powershell
$env:HMS_DATABASE_URL
Select-String HMS_DATABASE_URL .env -ErrorAction SilentlyContinue
```

Both must print nothing, or an address that ends in `/hms`. If not, run
`Remove-Item Env:HMS_DATABASE_URL` or take the line out of `.env`. Otherwise you back up one
database and upgrade another.

**Back up**, to a file outside the project folder, because it holds your data:

```powershell
docker compose up -d --wait db
docker compose exec db pg_dump -U hms -d hms -Fc -f /tmp/hms.dump
docker compose cp db:/tmp/hms.dump ../hms.dump
docker compose exec db rm /tmp/hms.dump
```

Go on only if this shows the file with a `Length` above 0:

```powershell
Get-Item ../hms.dump
```

**Upgrade:**

```powershell
# 1. Create the new databases and roles. PostgreSQL runs this file by itself only on an empty volume.
docker compose exec db psql -U hms -d postgres -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/02-databases.sql

# 2. Install the new packages
.venv\Scripts\activate
pip install -e ".[dev]"

# 3. Upgrade the hms database
alembic upgrade head
```

**Going back.** Phase 1 code cannot write to an upgraded database: it does not fill `recorded_at`,
which must not be empty. So stop the API, restore the backup into a database of its own and use
that. Changes made after the backup are not in it.

```powershell
docker compose exec db createdb -U hms hms_phase1
docker compose cp ../hms.dump db:/tmp/hms.dump
docker compose exec db pg_restore -U hms -d hms_phase1 --exit-on-error /tmp/hms.dump
docker compose exec db rm /tmp/hms.dump

git checkout 4a99ac7   # the last commit of Phase 1
.venv\Scripts\activate
pip install -e ".[dev]"
$env:HMS_DATABASE_URL = "postgresql+psycopg://hms:hms_local_dev@127.0.0.1:5433/hms_phase1"
uvicorn hms.main:create_app --factory --reload
```

`$env:` lasts only for this window. To keep the setting, put `HMS_DATABASE_URL=...` in `.env`.

### If the broker's volume is lost

RabbitMQ keeps its messages in the volume `rabbitmqdata`, so recreating the container is safe. If
the volume itself is lost, so are the events that waited in the queues and the dead letters. The
outbox has marked them as sent, so nothing resends them by itself, and `/audit/verify` still says
"valid": it cannot see an entry that was never written.

The steps below send **all** events in the outbox again. That only costs time: the audit log and
Billing ignore an event they have already handled. Do not pick only the newest events, because
older ones may have waited behind a stopped worker or as dead letters. This works only while the
outbox is complete: an event whose row was deleted cannot be sent again.

Where a step has two blocks, run **only the block for your version**. Do not start another version
during the recovery: they share port 8100 and the queues, so events could end up in the other
version's audit log.

**1. Stop the application**, so that nothing new overtakes the old events.

Microservices:

```powershell
docker compose --profile ms stop ms-gateway patients scheduling admissions billing audit billing-worker ms-audit-worker
```

M-async:

```powershell
docker compose --profile m-async stop gateway monolith-async audit-worker
```

**2. Back up** to files outside the project folder. Check that none is empty.

Microservices:

```powershell
foreach ($name in "patients", "scheduling", "admissions", "billing", "audit") {
    docker compose exec db pg_dump -U hms -d "hms_$name" -Fc -f "/tmp/hms_$name.dump"
    docker compose cp "db:/tmp/hms_$name.dump" "../hms_$name.dump"
    docker compose exec db rm "/tmp/hms_$name.dump"
}
Get-Item ../hms_*.dump
```

M-async:

```powershell
docker compose exec db pg_dump -U hms -d hms_mono -Fc -f /tmp/hms_mono.dump
docker compose cp db:/tmp/hms_mono.dump ../hms_mono.dump
docker compose exec db rm /tmp/hms_mono.dump
Get-Item ../hms_mono.dump
```

**3. Mark every event as not sent.**

Microservices:

```powershell
foreach ($name in "patients", "scheduling", "admissions", "billing", "audit") {
    docker compose exec db psql -U hms -d "hms_$name" -c "UPDATE outbox SET sent_at = NULL WHERE sent_at IS NOT NULL"
}
```

M-async:

```powershell
docker compose exec db psql -U hms -d hms_mono -c "UPDATE outbox SET sent_at = NULL WHERE sent_at IS NOT NULL"
```

**4. Microservices only: look for stays that Billing would get wrong.** Billing needs the events of
a stay in order. If a transfer was lost and a *later* event of the same stay was handled, the lost
transfer now arrives too late. While the stay is open, Billing accepts it, and the invoice will be
wrong without any error. This lists such stays and changes nothing:

```powershell
@'
\copy (SELECT id, event_id, convert_from(body, 'UTF8')::jsonb -> 'payload' ->> 'admission_id' FROM outbox WHERE routing_key IN ('admissions.PatientAdmitted', 'admissions.PatientTransferred', 'admissions.PatientDischarged', 'admissions.AdmissionCancelled')) TO '/tmp/stay_events.txt'
\connect hms_billing
CREATE TEMP TABLE stay_events (id bigint, event_id text, admission_id text);
\copy stay_events FROM '/tmp/stay_events.txt'
SELECT status, admission_id, total_minor FROM billing_accounts a
WHERE status <> 'void' AND EXISTS (
    SELECT FROM stay_events lost JOIN stay_events later USING (admission_id)
    WHERE admission_id = a.admission_id AND later.id > lost.id
      AND lost.event_id NOT IN (SELECT event_id FROM billing_processed_events)
      AND later.event_id IN (SELECT event_id FROM billing_processed_events));
'@ | docker compose exec -T db psql -U hms -d hms_admissions -v ON_ERROR_STOP=1
```

- **No rows:** go on with step 5.
- **`open`:** remove Billing's copy of the stay, as below, once per stay. Step 6 then sends all its
  events in order and Billing builds the account again, at today's prices. An open stay has no
  invoice and no payments yet. If the transfer was a dead letter, fix its cause first (for example
  a missing tariff).
- **`invoiced` or `paid`:** the resent transfer is refused and goes to `billing.admissions.dead`.
  The invoice does not include that transfer, and the system cannot correct an issued invoice.
  Note the ids, and after step 6 compare each invoice with the bed history in
  `GET /admissions/{id}`.

```powershell
@'
\set stay '<admission_id>'
BEGIN;
CREATE TEMP TABLE account AS SELECT id FROM billing_accounts WHERE admission_id = :'stay' AND status = 'open';
CREATE TEMP TABLE stay_events (id bigint, event_id text, admission_id text);
\copy stay_events FROM '/tmp/stay_events.txt'
DELETE FROM billing_processed_events WHERE EXISTS (SELECT FROM account)
    AND event_id IN (SELECT event_id FROM stay_events WHERE admission_id = :'stay');
DELETE FROM billing_charge_lines WHERE account_id IN (SELECT id FROM account);
DELETE FROM billing_stay_segments WHERE account_id IN (SELECT id FROM account);
DELETE FROM billing_accounts WHERE id IN (SELECT id FROM account);
COMMIT;
'@ | docker compose exec -T db psql -U hms -d hms_billing -v ON_ERROR_STOP=1
```

**5. Start the broker and empty its two work queues.** Events that arrived after the loss would
otherwise come before the older ones. Step 3 made sure that they are sent again. An error "not
found" is fine: a new broker has no queues yet.

```powershell
docker compose up -d --wait rabbitmq
docker compose exec rabbitmq rabbitmqctl purge_queue audit.all
docker compose exec rabbitmq rabbitmqctl purge_queue billing.admissions
docker compose exec db rm -f /tmp/stay_events.txt   # the list from step 4
```

**6. Start the application again.**

Microservices:

```powershell
docker compose --profile ms up -d
```

M-async:

```powershell
docker compose --profile m-async up -d
```

What stays different afterwards: resent events join the end of the audit chain (`occurred_at`
still says when the action happened), and a dead letter becomes one again unless its cause has been
fixed. In M-async, billing is part of the request, so only the audit log is affected.

### Demo users

Every demo user's password is `hms-demo`. They exist only in the local Keycloak, for synthetic data.

| User | Role | Can |
|---|---|---|
| `reception.rita` | receptionist | register patients, book appointments |
| `nurse.joy` | nurse | read records and FHIR, manage beds, transfer inpatients |
| `dr.ali` | doctor | read records, book, admit, transfer, discharge |
| `admin.sam` | admin | create wards, beds, practitioners. **No** patient records |
| `auditor.ana` | auditor | read and verify the audit log only |
| `billing.bea` | billing | view accounts and invoices, take payments. **No** clinical records |

### Try it

In the browser: open http://127.0.0.1:8000/docs, click **Authorize**, then
**Authorize** again and sign in as a demo user.

From PowerShell:

```powershell
# Log in as the receptionist and keep the token
$token = (Invoke-RestMethod -Method Post http://127.0.0.1:8080/realms/hms/protocol/openid-connect/token -Body @{grant_type="password"; client_id="hms-web"; username="reception.rita"; password="hms-demo"}).access_token

# Register a patient
Invoke-RestMethod -Method Post http://127.0.0.1:8000/patients -Headers @{Authorization="Bearer $token"} -ContentType "application/json" -Body '{"given_name":"Amina","family_name":"Khan","birth_date":"1990-04-12","gender":"female"}'
```

Keycloak's own admin console is at http://127.0.0.1:8080 (user `admin`, password `kc_local_dev`).

## API overview

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/patients` | Register a patient |
| `GET` | `/patients?q=` | Search by name or MRN |
| `GET` | `/patients/{id}` | Patient record (audited view) |
| `GET` | `/patients/{id}/fhir` | Patient as a FHIR R4 resource |
| `POST` | `/practitioners` | Add a practitioner |
| `POST` | `/appointments` | Book an appointment |
| `POST` | `/appointments/{id}/cancel` | Cancel an appointment |
| `GET` | `/appointments?practitioner_id=&day=` | A practitioner's day |
| `POST` | `/wards` | Create a ward |
| `GET` | `/wards` | Wards with live bed census |
| `POST` | `/wards/{id}/beds` | Add a bed |
| `GET` | `/wards/{id}/beds?status=` | Beds in a ward |
| `POST` | `/beds/{id}/status` | Housekeeping: cleaned, out of service |
| `POST` | `/admissions` | Admit a patient to a bed |
| `GET` | `/admissions?status=&ward_id=&patient_id=` | Find admissions |
| `GET` | `/admissions/{id}` | Admission with bed-movement history |
| `POST` | `/admissions/{id}/transfer` | Move the patient to another bed |
| `POST` | `/admissions/{id}/discharge` | Discharge with a disposition |
| `POST` | `/admissions/{id}/cancel` | Cancel an admission entered in error (within 24 h) |
| `GET` | `/billing/accounts?status=&patient_id=` | Billing accounts |
| `GET` | `/billing/accounts/{id}` | Account with charge lines and payments |
| `POST` | `/billing/accounts/{id}/payments` | Take a payment |
| `GET` | `/billing/tariffs` | Price list |
| `PUT` | `/billing/tariffs/{code}` | Change a price (admin) |
| `GET` | `/audit?subject_id=` | Audit trail, for example for one patient |
| `GET` | `/audit/verify` | Verify the hash chain |

## Project layout

```
src/hms/
├── main.py              # application factory
├── config.py            # HMS_* settings
├── db_models.py         # registers all models for Alembic
├── worker.py            # background consumers: audit and billing
├── services/            # the microservices: one app per module, and HTTP calls between them
├── shared/              # auth, db session, event bus, outbox, relay, consumer, errors
├── tools/               # command-line tools: Synthea FHIR import
└── modules/
    ├── patients/        # models · schemas · service · api · events · public · fhir
    ├── scheduling/
    ├── admissions/      # wards, beds, admit / transfer / discharge
    ├── billing/         # saga handlers, midnight census, invoices, payments
    └── audit/
migrations/              # Alembic migrations of the monolith
migrations_services/     # one Alembic history per service
tests/                   # API, concurrency, broker and architecture tests; e2e/ for the stacks
loadtests/               # Locust traffic model, stepped-load runner, results
compose.yaml             # PostgreSQL + Keycloak for development; RabbitMQ and the three versions
docker/                  # Keycloak realm (roles, clients, demo users), database setup, gateways
docs/
├── architecture/overview.md   # C4 diagrams, flows, evaluation
└── adr/                       # architecture decision records
```

Each module exposes only two things to the others: `public.py` (synchronous
queries) and `events.py` (domain events). In the microservices version these become HTTP
calls and broker messages.

## Roadmap

- [x] **Phase 1a:** Patients, Scheduling, Audit, architecture docs and ADRs
- [x] **Phase 1b:** Admissions & Beds; identity with Keycloak OIDC and role-based access; billing saga
- [x] **Phase 1c:** PostgreSQL in Docker, Alembic migrations, concurrency control
- [x] **Phase 1d:** Synthea synthetic data import
- [x] **Phase 1e:** Load-test baseline (Locust): found and fixed a pool deadlock; the audit chain is the measured ceiling ([results](loadtests/README.md))
- [x] **Phase 2:** The same modules as services, with a transactional outbox and a broker, and the three versions compared
- [ ] **Phase 3:** Chaos tests, observability, written report

## Documentation

- [Architecture overview](docs/architecture/overview.md)
- [ADR-0001: Modular monolith first](docs/adr/0001-modular-monolith-first.md)
- [ADR-0002: Python, FastAPI, SQLAlchemy](docs/adr/0002-python-fastapi-sqlalchemy.md)
- [ADR-0003: In-process event bus](docs/adr/0003-in-process-event-bus.md)
- [ADR-0004: Synthetic data only](docs/adr/0004-synthetic-data-only.md)
- [ADR-0005: Modules own their data](docs/adr/0005-modules-own-their-data.md)
- [ADR-0006: PostgreSQL, migrations and concurrency](docs/adr/0006-postgresql-migrations-and-concurrency.md)
- [ADR-0007: Bed management state machine](docs/adr/0007-bed-management-state-machine.md)
- [ADR-0008: Keycloak OIDC and role-based access](docs/adr/0008-keycloak-oidc-and-role-based-access.md)
- [ADR-0009: Billing as a choreographed saga](docs/adr/0009-billing-as-a-choreographed-saga.md)
- [ADR-0010: Synthea import through the service layer](docs/adr/0010-synthea-import-through-the-service-layer.md)
- [ADR-0011: Commit before serialising, bound audit waits](docs/adr/0011-commit-before-serialising-and-bounded-audit-waits.md)
- [ADR-0012: Split into five services on the monolith's budget](docs/adr/0012-microservices-decomposition.md)
- [ADR-0013: Write the audit log in the background](docs/adr/0013-asynchronous-audit.md)
