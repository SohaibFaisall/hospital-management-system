# Load tests

A Locust model of a hospital working day, run at stepped load. The same model measures all
three versions, so the architectures are compared like for like:

| Name | Deployment | Audit entry |
|---|---|---|
| M-sync | monolith | written inside the request |
| M-async | the same monolith | written in the background (the control) |
| MS | five services and two workers | written in the background |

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

## Running it without Docker

This is how the two Phase 1 runs were made. For the comparison, see "Docker stack" below.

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
| [`20261221-152428-m-sync`](results/20261221-152428-m-sync/summary.md) | A first run in Docker, before Phase 2 was finished; not part of the comparison |
| [`20261223-063500-comparison`](results/20261223-063500-comparison.md) | **The comparison of all three versions**: every table, and the list of its 16 folders |
| [`20261223-update-order`](results/20261223-update-order/summary.md) | Three features rolled out one process at a time, in different orders ([ADR-0014](../docs/adr/0014-change-effort.md)) |

The first two are analysed in [ADR-0011](../docs/adr/0011-commit-before-serialising-and-bounded-audit-waits.md),
the comparison in [ADR-0012](../docs/adr/0012-microservices-decomposition.md) and
[ADR-0013](../docs/adr/0013-asynchronous-audit.md).

Folders from 23 December that end in `-discarded` or `-replaced` are kept but not used. One run
lost mains power, three were made before the load of other programs was recorded, and six were
over the limit for that load. The [plan](results/20261223-004500-plan.md) has the rules. It was
changed twice during the day, and each change says which results had been seen.

After the runs, the program names in five `environment.json` files (`programs_pct`) were replaced
with categories by `generalise_programs.py`, because they say what was installed on the laptop.
Nothing else in the recorded files was changed.

The comparison measured commits `23c462e` and `b33b96d`, with one and the same image; the broker's
fixed hostname and named volume, the default of `SYNTHEA_DIR` (both in `compose.yaml`) and
`hide_parameters` in `src/hms/shared/db.py` were changed after it and were not measured. The same
is true of the way Billing places a transfer in a stay (`src/hms/modules/billing/service.py`).

Before publication, the Phase 2 history was rewritten to take the program names and a personal
folder path out of the older commits, which gave the commits new IDs. The recorded files keep the
IDs from the day of the run. In the measured commits, the rewrite changed only the default of
`SYNTHEA_DIR` in `compose.yaml` and one line of the implementation plan:

| Recorded ID | Same commit in this repository |
|---|---|
| `e974d36` | `92df918` |
| `14b1fd2` | `ca24699` |
| `23c462e` | `6cfa7e5` |
| `b33b96d` | `617e592` |

## Repeating the comparison

1. Build the images once: `docker compose --profile <version> build`. Then change nothing until
   the last run.
2. Close other programs, plug the laptop in and keep it awake.
3. Before **every** run, stop the application containers and restart `db` and `keycloak`. For
   `m-async` and `ms`, restart `rabbitmq` too; for `m-sync`, stop it. Wait until they are
   healthy, then run `prepare_stack.py --version <version>`.
4. Measure:

   | Runs | Command (add `--host http://127.0.0.1:8100 --version <version>`) |
   |---|---|
   | Speed, three per version, in rotated order | `run_baseline.py --docker-stats --steps 10,25,50,100,200` |
   | Delay, one per version | `run_baseline.py --docker-stats --lag-probe --steps 10,50,100,200 --step-seconds 180` |
   | Fault, one per service (no `--host`) | `fault_test.py --service <service>` |

5. After each speed or delay run, `run_record.py --version <version> --out <folder>` checks that
   nothing was lost. M-sync has no outbox to compare, so there it checks only the hash chain and
   missing invoices.
6. Name the folders `<timestamp>-speed<n>-<version>` and `<timestamp>-lag-<version>`, then build
   the tables: `python loadtests/compare_results.py <yyyymmdd> > comparison.md`.

The script that ran this sequence on 23 December is not in the repository. It also sent 80 signed
reads before each run, and wrote an `environment.json` with the load of other programs
(`OutsideLoad` in `run_record.py`), mains power and each container's CPU. `compare_results.py`
needs that file.

If you record program names in that file, run `generalise_programs.py` before you commit it.

Take speed figures only from runs **without** `--lag-probe`. The probe added 2.0 to 2.5 requests
per second in the steps it completed, and more in MS than in the monolith.

## Change effort

Count the lines of the three feature branches:

```powershell
python loadtests/change_effort.py effort/1-emergency-contact effort/2-emergency-fee effort/3-no-booking-while-admitted
```

To repeat the update runs, in Git Bash:

1. Keep your current image: `docker tag hms:dev hms:measured`.
2. Build the images from the commits, not from the working folder:
   `git archive 27a8c73 | docker build -t hms:effort-base -`, and in the same way `hms:effort-1`,
   `hms:effort-2` and `hms:effort-3` from the three branches.
3. `docker tag hms:effort-base hms:dev`, because every process starts on the old image.
4. `python loadtests/update_order.py --out loadtests/results/<name> <scenario> ...`. Every scenario
   first resets the measurement databases with `prepare_stack.py`, which takes about 4 minutes.
5. Afterwards, `docker tag hms:measured hms:dev`, and run `prepare_stack.py` for each version you
   want to use: the databases are still at the feature's migration.

`hms:dev` is the base **without** any feature. Do not run other tests of the stack in between.

## Docker stack

The importer reads Synthea's FHIR files from `./output/fhir`, where the
[README's Synthea command](../README.md#load-synthetic-patients-optional) writes them. If yours
are somewhere else, set `SYNTHEA_DIR`, for example in a `.env` file:
`SYNTHEA_DIR=C:/synthea/output/fhir`. `prepare_stack.py` stops before it changes anything if the
folder holds no `.json` files.

**Once, on a broker from an older checkout:** RabbitMQ refuses to declare a queue again with
other arguments (`PRECONDITION_FAILED`, 406). Delete the old queue, and the next start creates it
again. This also deletes the messages in it, so check first that it is empty:

```powershell
docker compose exec rabbitmq rabbitmqctl list_queues name messages
docker compose exec rabbitmq rabbitmqctl delete_queue billing.admissions
```

The same applies to `audit.all`, and to the exchange `hms.events`
(`src/hms/shared/topology.py` has the details).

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
`fault_<service>.md` (requests and failures per endpoint and phase, backlog, the time until events
from before the return were processed, end check) and exits with code 1 if anything was lost or
could not be checked. Prepare the stack again before the next run.

When the system fails, the inpatient task no longer uses up its beds: a refused or lost
admission gives the bed back, and a patient who may still be admitted is held until the stay
is finished (`inpatient.py`). The requests of a healthy stay are unchanged.
