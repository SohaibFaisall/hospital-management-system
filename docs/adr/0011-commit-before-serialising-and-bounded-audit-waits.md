# ADR-0011: Commit before serialising, and bound the wait for the audit lock

- **Status:** Accepted
- **Date:** 2026-12-20
- **Found by:** the first load-test baseline (Locust, `loadtests/`)

## Context

The first load test of the monolith ran a realistic hospital traffic mix (record
searches and views, registrations, appointments, admissions and discharges, billing)
at stepped load: 10, 25, 50, 100 and 200 simulated staff. Every request carried a
real Keycloak token.

Throughput rose steadily, and then **collapsed instead of levelling off**. At the
collapse, host CPU *fell*: the system wasn't overloaded, it was stuck. Failed requests
all took about 31 seconds and returned HTTP 500.

### Diagnosis

Reproduced on an isolated single-worker server with a burst of 150 audited reads,
then examined with `pg_stat_activity`, `pg_locks` and a `py-spy` dump of every thread:

| Observation | Meaning |
|---|---|
| 1 connection **held** the audit lock, *idle in transaction*, its last statement the audit `INSERT` | The lock holder's work was done, but it never committed |
| 14 connections waited on `Lock: advisory` | Requests queued for the audit chain |
| All **40** threads blocked: 14 in `_lock_chain`, 26 waiting for a pool connection | No thread was free |
| Server log: `QueuePool limit of size 5 overflow 10 reached … timeout 30.00` | The only way out was a 30 s pool timeout |

Reading FastAPI's routing code explained the missing step. For synchronous endpoints,
FastAPI serialises the response **on the shared thread pool**, and only after that
does it run the teardown of request-scoped dependencies, where our session committed.

So three limits waited on each other in a circle:

```mermaid
flowchart LR
    H[Request holding<br/>the audit lock] -- needs a free thread<br/>to serialise, then commit --> T[Thread pool<br/>40 threads]
    T -- every thread waits for<br/>the lock or a connection --> C[Connection pool<br/>15 connections]
    C -- every connection is held by<br/>a request waiting for the lock --> H
```

None of the three defaults is wrong alone: a tamper-evident chain needs a lock,
FastAPI's thread pool is sensible, and so is SQLAlchemy's pool. The deadlock emerges
only from their combination under load. That makes it an architecture finding, not
just a bug.

### A measurement mistake, caught

The first run's API shared port 8000 with a development server already running with
`--reload`. On Windows both could bind the port, so that run was partly served by
a single process. It was discarded. The runs below use exclusive ports, and the
database's connection count (up to 60 = 4 workers × 15) confirms all 4 workers took
traffic.

## Decision

1. **Commit in the endpoint's own thread.** A `TransactionalRoute` route class
   commits the request's session the moment the endpoint returns, before FastAPI
   serialises the response. The lock is released without needing another thread.
   Every module router uses it, and a test fails if one doesn't. The session
   dependency still commits at the end as a safety net (a no-op normally), and runs
   its blocking teardown outside the shared thread limit, as FastAPI does for its own.
2. **Bound the wait for the audit lock** (`HMS_AUDIT_LOCK_TIMEOUT_MS`, default 5 s).
   Under extreme overload a request now fails fast with **503 and `Retry-After: 1`**,
   and its change is rolled back with it, instead of queuing until a pool times out.
3. **Make capacity explicit.** Pool sizes, the pool timeout and the thread-pool size
   are settings (defaults unchanged), so the next experiments can vary them.

The guarantee that matters most is kept: an action and its audit entry still commit
together or not at all.

Rejected for now: taking the hash chain off the request path, with a single background
writer linking entries afterwards. It would remove the ceiling below, at the cost of
a short window in which entries aren't yet chained. It's a natural Phase 2 experiment.

## Evidence

Same machine, traffic model, data and 60-second steps; 4 uvicorn workers on exclusive
ports. Raw results are in `loadtests/results/`.

| Staff | Before: req/s | Before: p95 | Before: failures | After: req/s | After: p95 | After: failures |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 8.0 | 70 ms | 0 | 8.5 | 63 ms | 0 |
| 25 | 19.6 | 97 ms | 0 | 21.0 | 83 ms | 0 |
| 50 | 41.0 | 94 ms | 0 | 39.2 | 100 ms | 0 |
| 100 | 79.1 | 270 ms | 0 | 75.3 | 320 ms | 0 |
| **200** | **9.8** | **31 s** | **79 (deadlock)** | **97.3** | **1.5 s** | **0** |

At 200 staff, the fixed system served **10× the throughput with no failures**. During
the old run's stall, 57–58 of the 60 connections were waiting on the audit lock.

A regression test reproduces the deadlock in seconds. It starts a real server with
4 threads and 2 connections and fires 20 simultaneous audited reads. Before the fix,
15 of the 20 failed with the pool timeout; after it, all 20 succeed well within it.

## Consequences

- ✅ Overload now degrades gradually instead of collapsing.
- ⚠️ **The audit chain is now the measured ceiling.** At 200 staff, every audited
  endpoint (record views, registrations, appointments, admissions, discharges,
  payments) had the *same* p50 of about 1.1 s, while unaudited reads (searches, ward
  census, billing lists) stayed around 200 ms. About 57 audited requests per second
  pass through the chain, roughly 17 ms each, one at a time. This is the cost of a
  single, strictly ordered, tamper-evident log inside every transaction, and it's
  exactly what Phase 2 should be compared against.
- ⚠️ The commit now happens before response serialisation. If serialisation itself
  failed (a programming error), the change would already be saved while the client
  got a 500. Previously it would have rolled back. Response models are covered by
  tests, so this is accepted.
- ⚠️ Threats to validity: Locust, the API, PostgreSQL and Keycloak all ran on one
  4-core laptop, so they compete for CPU. Windows' networking and process model differ
  from a Linux server. Results are for comparison between versions on this machine,
  not absolute capacity figures.
