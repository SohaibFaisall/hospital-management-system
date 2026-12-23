# ADR-0012: Split into five services on the monolith's budget

- **Status:** Accepted
- **Date:** 2026-12-23
- **Tables:** [all measurements](../../loadtests/results/20261223-063500-comparison.md), built by
  `loadtests/compare_results.py`; the [plan](../../loadtests/results/20261223-004500-plan.md)
  was written before the first run

## Context

The research question compares a modular monolith with microservices of the same system. For
that, both versions need the same domain logic, the same hardware and the same traffic.

## Decision

### 1. One service per module

| Service | Owns | Calls |
|---|---|---|
| `patients` | patient records, FHIR export | none |
| `scheduling` | practitioners, appointments | Patients |
| `admissions` | wards, beds, admissions | Patients, Scheduling |
| `billing` and `billing-worker` | accounts, invoices, payments, tariffs | none |
| `audit` and `ms-audit-worker` | the hash-chained log | none |

- All services run the monolith's module code from the same image. Only the wiring differs.
- Each service has its own database and database user on one PostgreSQL server.
- "Does this patient or practitioner exist?" is an HTTP call with a 2 s limit. If it fails, the
  caller gets **503 with `Retry-After`** and nothing is saved.
- Everything else travels as events through an outbox and RabbitMQ
  ([ADR-0013](0013-asynchronous-audit.md)).
- An nginx gateway routes by path and hides `/internal`.

### 2. The same budget for the application tier

Every version gets **3.0 CPUs and 2048 MB** for its application tier. A test reads the limits
from `compose.yaml` and fails if one version gets more. The gateway, the workers and RabbitMQ
count against that budget, because they are the price of the architecture. PostgreSQL and
Keycloak get 1.0 CPU and 1024 MB each, in every version.

| Version | Split of the 3.0 CPUs |
|---|---|
| M-sync | monolith 2.8, gateway 0.2 |
| M-async | monolith 2.2, audit worker 0.3, RabbitMQ 0.3, gateway 0.2 |
| MS | see "Final" below |

The monolith runs four worker processes, and each service runs one.

### 3. How the microservices' share was tuned

These are **development measurements** of 22 December: one run each, 90 s per step, no results
folder. They chose the split and are not part of the comparison.

CPU / memory limits:

| Container | Start | First retune (rejected) | Final |
|---|---|---|---|
| `patients` | 0.6 / 320M | 0.9 / 480M | 0.7 / 480M |
| `scheduling` | 0.4 / 256M | 0.3 / 256M | 0.3 / 256M |
| `admissions` | 0.5 / 320M | 0.4 / 224M | 0.6 / 224M |
| `billing` | 0.3 / 224M | 0.3 / 192M | 0.3 / 192M |
| `audit` | 0.3 / 224M | 0.2 / 192M | 0.2 / 192M |
| `billing-worker` | 0.2 / 128M | 0.2 / 128M | 0.2 / 128M |
| `ms-audit-worker` | 0.2 / 128M | 0.3 / 128M | 0.3 / 128M |
| `rabbitmq` | 0.3 / 384M | 0.3 / 384M | 0.3 / 384M |
| `ms-gateway` | 0.2 / 64M | 0.1 / 64M | 0.1 / 64M |

| Split | Staff | req/s | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| Start | 50 | 42.9 | 11 | 30 |
| First retune | 50 | 44.0 | 12 | 53 |
| Final | 50 | 43.6 | 11 | 27 |
| Start | 150 | 78.3 | 880 | 1400 |
| First retune | 150 | 84.7 | 53 | 2800 |
| Final | 150 | 81.8 | 830 | 1200 |

Seconds held back by the CPU limit, in 90 s at 150 staff:

| Container | Start | First retune | Final |
|---|---:|---:|---:|
| `patients` | 136.2 | 19.0 | 102.6 |
| `scheduling` | 0.4 | 5.9 | 3.2 |
| `admissions` | 8.2 | 162.9 | 18.7 |
| `billing` | 20.2 | 41.8 | 24.8 |
| `audit` | 0.4 | 0.7 | 0.6 |
| `billing-worker` | 6.5 | 19.8 | 14.2 |
| `ms-audit-worker` | 54.2 | 39.3 | 30.9 |
| `rabbitmq` | 3.4 | 7.1 | 5.6 |
| `ms-gateway` | 0.3 | 1.8 | 1.7 |

**The criterion was p95.** The first retune had the best throughput and median, but p95 doubled
and Admissions was held back most. With another criterion, another split would have been
chosen.

## Evidence

Nine speed runs, three per version, in rotated order. Values are the median (minimum to
maximum). M-async is the fair partner for MS, because both write the audit log in the
background. The step from M-sync to M-async is in [ADR-0013](0013-asynchronous-audit.md).

| Staff | Metric | M-async | MS | Difference |
|---:|---|---:|---:|---|
| 50 | requests per second | 42.8 (42.2 to 42.9) | 42.0 (41.9 to 43.5) | ranges overlap |
| 50 | p95, ms | 37 (33 to 47) | 64 (37 to 76) | ranges overlap |
| 100 | requests per second | 83.5 (83.2 to 84.3) | 66.8 (64.5 to 68.7) | 20% lower |
| 100 | p95, ms | 73 (58 to 88) | 860 (810 to 880) | about 12 times |
| 200 | requests per second | 107.8 (102.0 to 111.2) | 68.8 (67.8 to 69.5) | 36% lower |
| 200 | p95, ms | 1500 (1500 to 1800) | 2900 (2700 to 2900) | about 2 times |
| 50 | application CPU, % of one core | 71 (68 to 72) | 88 (83 to 92) | 24% higher |
| 50 | application memory, MB | 612 (549 to 619) | 687 (645 to 731) | 12% higher |

Simulated staff wait for each answer, so a slow version also gets fewer requests. From 100 staff
on, throughput and p95 are therefore two views of one limit, not two separate findings.

- **Up to 50 staff**, throughput and p95 cannot be told apart. MS used more CPU for the same
  work.
- **From 100 staff**, MS served fewer requests and answered more slowly.
- **At 200 staff**, MS also refused 70, 107 and 72 requests in its three runs (1.7% to 2.6%).
  All were 503s on admissions and appointments, the two calls that depend on Patients. The
  requests per second include them: MS served 66.0 to 68.3 successful ones. The monolith
  versions had no failed request.

**Our explanation, not a measurement:** with this split, Patients reached its share first. Its
container averaged 62 to 66% of one core from 100 staff on, against a limit of 70%, and was held
back for 131 s (130 to 134) per run. At 200 staff the MS application tier used 184% of its 300%,
but Patients could not use the rest. In the monolith all modules share one pool.

**How high the ceiling is depends on the split, and the final runs tested only one.**

- More CPU for Patients may only move the limit. The first retune gave it 0.9 instead of 0.6
  CPUs, taken from other containers. Throughput at 150 staff rose only from 78.3 to 84.7
  requests per second, p95 doubled, and Admissions was held back instead.
- Patients was not the only container held back. Billing was too, for 72 s (53 to 79) per run
  against its limit of 0.3.
- Each service runs one process, the monolith four. That may also limit MS.
- **An open conflict:** in development, this same split served 81.8 requests per second at 150
  staff. The final runs gave 66.8 at 100 and 68.8 at 200. We do not know why.

### Stopping one service

One run each, 50 staff: 60 s healthy, 60 s stopped, 120 s recovery.

| Stopped | Failed while stopped | Older events processed | Queue first empty | Lost events |
|---|---:|---:|---:|---:|
| `patients` | 677 of 891 requests | 0.6 s | no queue | 0 of 6,329 |
| `billing-worker` | 0 of 2,705 | 18.9 s | 25.0 s | 0 of 8,065 |
| `ms-audit-worker` | 0 of 2,680 | 29.3 s | 49.5 s | 0 of 8,212 |

Both times count from the return of the service. "Older events" were written before it. The queue
empties later, because new events keep arriving.

- **Either worker could stop for a minute without a failed request.** Its work waited and was
  caught up.
- **Patients is a hard dependency.** Every patient request, admission and appointment failed.
  Wards, billing lists and payments went on without a failure. Only 891 requests were sent,
  against about 2,700 in the other tests, because a failed one took 2.8 s (median) and staff
  wait for the answer.
- Discharges and bed changes were **not tested** in that minute: without new admissions, the
  simulated staff sent none.
- M-sync is one process, so it has nothing to stop separately. That is stated, not measured.

## Consequences

- ✅ A background worker can stop for a while without failed requests.
- ✅ Domain code is unchanged, so the comparison is about architecture.
- ⚠️ At 50 staff, MS used 24% more CPU and 12% more memory than M-async for the same work.
- ⚠️ CPU cannot move between services. The split has to match the traffic.
- ⚠️ A stopped service answers with the gateway's **502, without `Retry-After`**, and sometimes
  504. In the Patients test, 584 requests got 502 and 44 got 504. Only calls between services
  give the 503.
- ⚠️ A **hung** Patients service is worse than a stopped one. With 50 or more simultaneous
  admissions, the waiting calls fill the request threads. The slowest 503 took 2.31, 4.15, 6.18
  and 10.31 s for 30, 50, 100 and 200 admissions, and `/health` stalled for 1 to 2 s.
  (Development measurement, no results folder.)
- ⚠️ Each call between services runs in an extra thread, to keep the 2 s limit. That costs about
  0.13 ms, in MS only. (Development measurement, no results folder.)

## Threats to validity

- **One laptop.** The load generator, database and application share 4 cores (8 threads).
  Windows and other programs run there too.
- **The rule for outside load came after the first pass had been seen.** In that pass, M-async
  served 59.9 requests per second at 200 staff, M-sync 113.4 and MS 50.9. Outside load had not
  been recorded, so the whole pass was replaced. Attempts over the limit were repeated. A cap on
  repeats was added later, after all speed runs; no run reached it without a valid attempt.
- **The load is closed-loop.** Staff wait for each answer, so a slow version gets fewer requests.
  At 100 and 200 staff the versions did different amounts of work, and their CPU cannot be
  compared directly. At 200 staff MS used about 27 ms of CPU per request, M-async about 21 ms.
- **Three runs per version** show spread but do not support a significance test. Delay and fault
  runs were made once.
- **The MS split was tuned** on single runs of this same workload, and other splits were not
  tried in the final runs. The monolith split was not retuned.
- **Processes differ:** four for the monolith, one per service.
- **One PostgreSQL server** for all services. Separate servers would isolate faults better and
  cost more.
- **Docker on Windows** adds virtual networking that a Linux server would not have. MS makes
  more network calls, so it may be hit harder.
- **MS changes two things**, the deployment and the audit. M-async separates them, but it also
  gives the monolith less CPU than M-sync (2.2 instead of 2.8), because its worker and RabbitMQ
  need a share.
- **The traffic is a model**, not a measured hospital day, and Synthea's patients are
  US-shaped.
- **Faults were clean stops**, not crashes. PostgreSQL, Keycloak, RabbitMQ and the gateway were
  never stopped.

These results describe this system, on this laptop, with this traffic. They do not say that
microservices are slower in general. Independent teams, separate deployment and scaling a
service over several machines were not measured.
