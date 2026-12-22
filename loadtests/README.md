# Load tests

A Locust model of a hospital working day, run at stepped load. The same model will
measure Phase 2 (microservices), so the two architectures are compared like for like.

## What one simulated staff member does

| Weight | Task | Role | Writes to the audit chain? |
|---:|---|---|---|
| 10 | Search patients by name | receptionist | no |
| 8 | Open a patient record | nurse | yes (record view) |
| 4 | Ward census | nurse | no |
| 3 | FHIR export of a record | doctor | yes |
| 3 | Register a patient | receptionist | yes |
| 3 | Book an appointment | receptionist | yes |
| 2 | Inpatient stay: admit → discharge (invoice issued) → bed cleaned | doctor, nurse | yes |
| 2 | Billing worklist | billing | no |
| 1 | Settle an invoice (a 422 when two clerks race is correct, not a failure) | billing | yes |

Each staff member waits 0.5–2 s between tasks. Every request carries a real
Keycloak token for its role.

## Running it

PostgreSQL and Keycloak must be up, with Synthea patients imported. Start the API on
a port nothing else uses (a `--reload` dev server on the same port would take part
of the traffic, see ADR-0011):

```powershell
pip install -e ".[load]"
uvicorn hms.main:create_app --factory --host 127.0.0.1 --port 8100 --workers 4 --log-level warning
python loadtests/run_baseline.py --host http://127.0.0.1:8100 --label "what you are testing"
```

Each run starts with a 20 s unmeasured warm-up (every worker fetches Keycloak's
signing keys and opens connections), then runs each step for 60 s. Results go to
`loadtests/results/<timestamp>/`: `summary.md`, `summary.json` and Locust's raw CSVs.

## Results so far

| Run | What it shows |
|---|---|
| [`20261220-180922-before-fix`](results/20261220-180922-before-fix/summary.md) | Deadlock at 200 staff: 9.8 req/s, 31 s timeouts |
| [`20261220-181532-after-fix`](results/20261220-181532-after-fix/summary.md) | 97 req/s at 200 staff, no failures; the audit chain is the ceiling |

The analysis is in [ADR-0011](../docs/adr/0011-commit-before-serialising-and-bounded-audit-waits.md).

## Docker stack

`python loadtests/prepare_stack.py --version m-sync` recreates that version's databases, migrates and
imports Synthea (1,000 patients, 821 practitioners). Build the images first (`docker compose --profile <version> up -d
--build`). It stops every version's application services, empties the broker's queues and starts only the
chosen version. Add `--docker-stats` to `run_baseline.py` to record
each container's CPU and memory per step (`docker stats`).

`--version ms` does the same for the microservices: it imports patients into the `patients`
service and practitioners into `scheduling`, waits until every outbox event of every service is
in the audit log, and sends each service one signed request before it reports ready.

## Delays and faults

Name the version on a Docker stack. The runner then checks that it is the version running, and
records the commit, image, container limits and whether the working tree was clean:

```powershell
python loadtests/prepare_stack.py --version ms
python loadtests/run_baseline.py --host http://127.0.0.1:8100 --version ms --docker-stats --lag-probe --label "microservices"
```

`--lag-probe` adds two measurements per step (method and limits in `lag_probe.py` and in the
summary):

- **audit lag**, `recorded_at - occurred_at` of every audit entry of the step, read only once
  every event written during the step has its entry (the next step waits for that);
- **invoice lag**, from a discharge response to the invoice, timed by a probe patient who is
  admitted and discharged on a fixed schedule, one slot every 2 s, whether or not earlier
  invoices have arrived. A step with a slot the system was too busy to take is marked
  incomplete. The probe is extra load, and not the same for every version: it polls while an
  invoice is pending, so slower invoices mean more requests. Each step's rate is reported.

The fault test stops one service for a minute under 50 staff, starts it again and checks that
nothing was lost:

```powershell
python loadtests/prepare_stack.py --version ms
python loadtests/fault_test.py --version ms --service patients
```

`--service` takes `patients`, `scheduling`, `admissions`, `billing`, `audit`, `billing-worker`
or `ms-audit-worker` for `ms`, and `audit-worker` for `m-async`; M-sync is one process. It writes
`fault_<service>.md` (requests and failures per endpoint and phase, backlog, drain time, end
check) and exits with code 1 if anything was lost or could not be checked. Prepare the stack
again before the next run.

When the system fails, the inpatient task no longer uses up its beds: a refused or lost
admission gives the bed back, and a patient who may still be admitted is held until the stay
is finished (`inpatient.py`). The requests of a healthy stay are unchanged.
