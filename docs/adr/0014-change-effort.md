# ADR-0014: What a change costs in each version

- **Status:** Accepted as a result. The three features are not part of the system.
- **Date:** 2026-12-23
- **Design and predictions, written before building:**
  [change-effort design](../superpowers/specs/2026-12-23-phase-3-change-effort-design.md)
- **Update runs:** [all steps](../../loadtests/results/20261223-update-order/summary.md)

## Context

The research question also asks about **change effort**: how much work the same feature is in each
version. Lines of code are only part of it. A change also has to reach a running system without
breaking it.

## What was done

Three features with different reach were built in both versions, each on its own branch from commit
`27a8c73`:

| Branch | Feature | Reach |
|---|---|---|
| `effort/1-emergency-contact` | A patient can have an emergency contact | one module |
| `effort/2-emergency-fee` | An emergency admission costs a second fee | one module **tells** another (event) |
| `effort/3-no-booking-while-admitted` | No booking for a patient who is in hospital | one module **asks** another |

Every branch has three commits: what both versions need, what only the monolith needs, and what only
the microservices need. A version's effort is the shared commit plus its own. A line belongs to one
version only if the other passes the feature's tests without it. An independent AI reviewer, which
had not written the code, checked the sorting.

Then the features were rolled out in Docker, one process at a time, in different orders. After every
step, a few requests were sent and the damage was counted.

## Result

**A change inside one module costs the same in both versions. A change that crosses modules costs
more in the microservices. The lines are only part of that cost: the order of the update matters too,
and a wrong order lost invoices or refused every booking.**

### Lines of code

Files, and lines added and removed. Written by `loadtests/change_effort.py`.

| Feature | Part | Monolith | Microservices |
|---|---|---|---|
| 1. Emergency contact | Production | 2 files, +14 -2 | 2 files, +14 -2 |
| | Migrations and configuration | 1 file, +27 | 1 file, +27 |
| | Tests | 1 file, +52 -1 | 1 file, +52 -1 |
| 2. Emergency fee | Production | 5 files, +15 -3 | 5 files, +15 -3 |
| | Migrations and configuration | 1 file, +49 | 2 files, +71 |
| | Tests | 3 files, +107 | 4 files, +111 |
| 3. No booking in hospital | Production | 4 files, +22 | 7 files, +48 -7 |
| | Migrations and configuration | none | 1 file, +1 |
| | Tests | 1 file, +35 | 3 files, +109 -8 |

- **Feature 2:** the production code is identical. Much of the difference in migrations is the
  standard header of a second file.
- **Feature 3:** the monolith's own part is 4 lines, one function call. The microservices need an
  internal route, a client method, a setting, and tests for a service that is down or hangs. An
  existing end-to-end test also had to change.

### Updating the running system

| Feature | | M-sync | M-async | MS |
|---|---|---|---|---|
| 1 | Processes to update | 1 | 1 (`monolith-async`) | 1 (`patients`) |
| | Databases to migrate | 1 | 1 | 1 |
| 2 | Processes to update | 1 | 2 | 3 (`admissions`, `billing-worker`, `ms-audit-worker`) |
| | Databases to migrate | 1 | 1 | 2 (Admissions, Billing) |
| | Safe order after the migrations | none needed | audit worker, then monolith | both workers, then `admissions` |
| 3 | Processes to update | 1 | 1 (`monolith-async`) | 2 (`admissions`, `scheduling`) |
| | Databases to migrate | 0 | 0 | 0 |
| | Safe order | none needed | none needed | `admissions`, then `scheduling` |

A new column must exist before the code that uses it, in every version. The M-sync column, and
M-async for features 1 and 3, follow from the design and were not run.

What happened in Docker. Each order was run once:

| Order | Result |
|---|---|
| 1, MS: `patients` alone | no problems |
| 2, MS: workers first | no problems |
| 2, MS: `admissions` first | Two stays: no invoice for either, 6 dead letters, 2 events missing from the audit log |
| 2, MS: Billing's new price last | The emergency stay had no invoice. The normal stay was fine |
| 2, M-async: audit worker first | no problems |
| 2, M-async: monolith first | 2 events missing from the audit log. Both invoices were right |
| 3, MS: `admissions` first | no problems |
| 3, MS: `scheduling` first | **Every** booking answered 503, until `admissions` was updated |

- **In feature 2, every request succeeded, also in the wrong order.** Nobody at the desk would have
  noticed. The damage was only visible in the dead-letter queues and the missing invoices.
- **Ordinary stays were hit too.** The new field is in every admission event, and an old worker
  rejects a field it does not know.
- **Finishing the update did not repair the damage.** New stays were right again, but nothing sends
  the dead letters again by itself. The [recovery steps](../../README.md#if-the-brokers-volume-is-lost)
  resend every event and should repair it; that was not tried here.
- **The cause in feature 2 is the message broker, not the split.** M-async is a monolith and has the
  same trap. It loses less, because its billing is still a function call.

### Contracts changed

| Feature | Public API | Events | Between services (MS only) |
|---|---|---|---|
| 1 | two optional fields when registering; also in the answers of registration, record and search | none | none |
| 2 | `emergency` when admitting and in every admission | `PatientAdmitted.emergency` | the same event, now read by processes updated separately |
| 3 | a new reason for 409 when booking | none | `GET /internal/admitted-patients/{id}/exists` |

### New ways to fail

- **Feature 3, MS:** bookings now need Admissions. With it stopped, both bookings answered 503,
  although Scheduling was healthy.
- **Feature 3, MS:** Admissions already asked Scheduling about practitioners. Now they need each
  other. Under heavy load, their request threads could wait for each other until the 2-second limit.
  This follows from reading the code; it was not measured.
- **Feature 2, M-async and MS:** a process that is not updated in time rejects events, as shown above.

The monolith got no new way to fail between processes.

## Predictions

| Predicted before building | Outcome |
|---|---|
| 1: equal lines, one process, no order | right |
| 2: about equal lines | right for production code and tests; the migrations were 71 lines against 49 |
| 2: three processes **and Billing's database** | **incomplete:** the Admissions database needs a migration too |
| 2: price first, then workers, then `admissions` | right; both wrong orders did damage |
| 2: M-async has the same trap | right |
| 3: clearly more lines in MS, two processes, `admissions` first | right |
| 3: the two services need each other while running | right |

## Consequences

- ✅ Good module boundaries kept every change small in **both** versions. Most of the code is shared.
- ✅ A change inside one service can be released alone.
- ⚠️ An event is a contract. Here, consumers must be updated before the producer. A consumer that
  ignores unknown fields would remove the trap, but it would also hide real mistakes. That is not
  changed here, because the comparison describes the system as it was measured.
- ⚠️ Dead letters need an alarm. Without one, lost invoices go unnoticed. Monitoring is a later part
  of Phase 3.
- The branches are not merged. Feature 3 would refuse some bookings in the load test, so `main` would
  no longer match the published measurements.

## Threats to validity

- **One repository and shared module code.** That keeps the comparison fair, but it **understates**
  the effort for microservices with separate repositories and teams.
- **One project wrote everything:** both versions, the features and the predictions, with AI
  assistance. The reviewer was also an AI model.
- **Three chosen features.** They are examples, not a sample of real changes.
- **Lines are not hours.** Comments, blank lines and file headers are counted. No time was measured.
- **Where shared tests are counted.** Tests of shared rules run against the monolith and count as
  shared. For feature 3 one could count those 35 lines for the monolith only; the microservices would
  then have 74 test lines instead of 109, still about twice the monolith's.
- **Each order was run once,** with two stays or two bookings per step, not under load. Requests
  during the seconds in which a process restarts were not counted.
- **Images and branches differ slightly.** After the images were built, the review removed one test
  and corrected one comment. The code that runs is the same.
- **The first seven runs used an earlier version of the script.** It did not report a new field that is
  ignored after the update. Their recorded notes were checked by hand: no field was.
