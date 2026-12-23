# ADR-0013: Write the audit log in the background

- **Status:** Accepted for M-async and the microservices. The monolith's default stays
  synchronous (`HMS_AUDIT_MODE=sync`).
- **Date:** 2026-12-23
- **Tables:** [all measurements](../../loadtests/results/20261223-063500-comparison.md), built by
  `loadtests/compare_results.py`
- **Measured code:** see the [load-test guide](../../loadtests/README.md#results-so-far). The
  broker's volume and the hiding of SQL values in errors came later.

## Context

In Phase 1, a change and its audit entry commit together. The entries form one hash chain, so
requests wait for each other at its lock ([ADR-0011](0011-commit-before-serialising-and-bounded-audit-waits.md)).

Separate services cannot share that transaction. The microservices therefore change two things
at once: the deployment and the audit. A third version, **M-async**, separates the effects. It
is the monolith with background audit.

## Decision

1. The request saves its change and an event in an **outbox** table, in one transaction.
2. A relay sends the outbox rows to RabbitMQ and marks a row as sent only after the broker has
   confirmed it.
3. One worker extends the hash chain. It acknowledges a message after its own commit.
4. A message that keeps failing goes to a dead-letter queue. An unreachable database is not the
   message's fault: the message is delivered again.

### What stays and what changes

| | M-sync | M-async and MS |
|---|---|---|
| A saved change without an audit entry | impossible | only until the worker has caught up, as long as the broker keeps its data (see [Consequences](#consequences)) |
| Entry exists when the response returns | yes | no |
| Tampering is detected | yes | yes, once the entry is in the chain |
| Order in the chain | order of the writes | order of arrival; `occurred_at` keeps the time of the action |

In MS, billing also becomes asynchronous: the invoice follows the discharge. In M-async, billing
stays in the request, so only the audit changes.

## Evidence

Speed: three runs per version, median (minimum to maximum). "Overlap" means that the ranges
touch, so these runs cannot tell the versions apart. "One step" means that they are one rounding
step of Locust apart, which is no clear difference either. Delays: one run per version, 180 s per
step.

Simulated staff wait for each answer, so a slow version gets fewer requests. At 100 and 200 staff,
throughput and response time are not independent, and CPU belongs to different amounts of work.

### Requests per second

| Staff | M-sync | M-async | MS | M-sync to M-async | M-async to MS |
|---:|---:|---:|---:|---|---|
| 10 | 8.5 (8.1 to 8.6) | 8.6 (8.5 to 8.7) | 8.3 (8.1 to 8.7) | overlap | overlap |
| 25 | 21.2 (20.6 to 21.8) | 21.9 (21.4 to 22.0) | 21.5 (21.3 to 21.6) | overlap | overlap |
| 50 | 43.3 (42.4 to 44.1) | 42.8 (42.2 to 42.9) | 42.0 (41.9 to 43.5) | overlap | overlap |
| 100 | 84.2 (83.1 to 84.4) | 83.5 (83.2 to 84.3) | 66.8 (64.5 to 68.7) | overlap | lower, -20% |
| 200 | 115.3 (111.2 to 122.9) | 107.8 (102.0 to 111.2) | 68.8 (67.8 to 69.5) | overlap | lower, -36% |

### p50, ms

| Staff | M-sync | M-async | MS | M-sync to M-async | M-async to MS |
|---:|---:|---:|---:|---|---|
| 10 | 20 (18 to 20) | 16 (15 to 17) | 14 (13 to 14) | one step | one step |
| 25 | 16 (16 to 17) | 12 (12 to 13) | 12 (12 to 12) | lower | overlap |
| 50 | 14 (13 to 14) | 12 (11 to 12) | 13 (13 to 15) | one step | one step |
| 100 | 17 (14 to 18) | 16 (15 to 17) | 290 (240 to 320) | overlap | higher |
| 200 | 510 (430 to 580) | 530 (490 to 640) | 2200 (2100 to 2200) | overlap | higher |

### p95, ms

| Staff | M-sync | M-async | MS | M-sync to M-async | M-async to MS |
|---:|---:|---:|---:|---|---|
| 10 | 42 (40 to 42) | 35 (33 to 38) | 34 (31 to 35) | lower | overlap |
| 25 | 45 (40 to 45) | 32 (31 to 35) | 30 (30 to 33) | lower | overlap |
| 50 | 40 (40 to 41) | 37 (33 to 47) | 64 (37 to 76) | overlap | overlap |
| 100 | 96 (58 to 130) | 73 (58 to 88) | 860 (810 to 880) | overlap | higher |
| 200 | 1400 (1100 to 1400) | 1500 (1500 to 1800) | 2900 (2700 to 2900) | one step | higher |

### Application-tier CPU, % of one core

| Staff | M-sync | M-async | MS |
|---:|---:|---:|---:|
| 50 | 47 (47 to 50) | 71 (68 to 72) | 88 (83 to 92) |
| 100 | 97 (84 to 100) | 146 (138 to 147) | 176 (173 to 178) |
| 200 | 185 (184 to 189) | 224 (219 to 234) | 184 (182 to 188) |

At 200 staff that is about 16 ms of CPU per request in M-sync, 21 ms in M-async and 27 ms in MS.

### Application-tier memory, MB

| Staff | M-sync | M-async | MS |
|---:|---:|---:|---:|
| 50 | 361 (357 to 384) | 612 (549 to 619) | 687 (645 to 731) |
| 200 | 410 (406 to 435) | 671 (614 to 681) | 728 (677 to 757) |

### Audit delay, seconds from the action to its entry

| Staff | Version | Entries | p50 | p95 | max |
|---:|---|---:|---:|---:|---:|
| 50 | M-sync | 5,672 | 0.003 | 0.014 | 0.305 |
| 50 | M-async | 5,690 | 0.044 | 0.085 | 0.308 |
| 50 | MS | 5,598 | 0.040 | 0.095 | 0.304 |
| 100 | M-sync | 10,586 | 0.007 | 0.122 | 1.679 |
| 100 | M-async | 10,457 | 21.1 | 24.8 | 25.5 |
| 100 | MS | 8,271 | 0.185 | 0.454 | 0.840 |
| 200 | M-sync | 12,035 | 0.564 | 0.923 | 1.791 |
| 200 | M-async | 12,810 | 147.3 | 156.2 | 156.8 |
| 200 | MS | 7,825 | 0.210 | 0.472 | 0.961 |

The three M-async attempts over the limit for outside load gave other medians at 100 staff: 28.2,
1.7 and 9.9 s. At 200 staff they gave 135, 122 and 129 s. So "minutes behind at 200 staff" is
stable, but the 21 s at 100 staff is not.

In the MS run, 401 of 12,217 requests failed at 200 staff. The other two versions had no failures.

### Invoice delay, seconds from the discharge response to the invoice

89 discharges per version and step, checked every 0.1 s.

| Staff | M-sync p50 / p95 | M-async p50 / p95 | MS p50 / p95 |
|---:|---:|---:|---:|
| 10 | 0.023 / 0.038 | 0.026 / 0.042 | 0.143 / 0.167 |
| 50 | 0.031 / 0.049 | 0.036 / 0.071 | 0.168 / 0.394 |
| 100 | 0.042 / 0.078 | 0.049 / 0.204 | 0.264 / 0.777 |
| 200 | incomplete | incomplete | incomplete |

In M-sync and M-async the invoice exists when the response returns, so their values are the
cost of asking for it. At 200 staff the probe could not keep its schedule: it completed 52 (M-sync), 47
(M-async) and 68 (MS) of 89 discharges. Its values there are in the full tables, but should not
be compared.

## What the results show

**M-sync to M-async: the effect of background audit.**

- It made light load slightly faster. p95 was lower at 10 and 25 staff, and the median at 25.
- It gave **no clear gain at the ceiling**. At 200 staff the speed runs cannot tell the two
  versions apart. Their medians favour M-sync (115.3 against 107.8 requests per second), but
  M-async starts that step with audit work left over from 100 staff. The delay runs clear that
  work first, and they point the other way: 109.1 for M-async against 100.2 for M-sync. Those
  are single runs with a probe.
- It cost more: about 50% more application CPU at 50 and 100 staff, and 64 to 73% more memory.
- **From 100 staff the background audit fell behind.** The median delay was 21 s at 100 staff
  (2 to 28 s in the other attempts) and 147 s at 200 (122 to 135 s). After the load stopped, the
  backlog took 22 s and 157 s to clear. At 200 staff events came in faster than they were
  recorded, so a longer load would probably give a longer delay.

*Our explanation, not a measurement:* the work moved instead of disappearing. Every event is now
written to the outbox, sent, and written again to the log. Two limits were close at 200 staff,
and we did not test which one holds M-async back:

- PostgreSQL averaged 93% of its one CPU, against 57% in M-sync.
- The monolith's container averaged 196 to 202% of its 220% and was held back for 60 to 100 s
  per run. In M-sync it may use 280%.

*Why the audit fell behind is only partly known.* None of these causes was tested:

- **The worker's CPU share, at 100 staff.** The worker averaged 28% of one core against a limit
  of 30%, so it had almost no room left. About 58 events arrived per second, and we estimate that
  it recorded about 51. (The estimate assumes steady arrivals, recorded in order, and uses the
  22 s backlog at the end.) The delay there probably depends on the share we chose. MS has the
  same share, but only about 46 events per second arrived, and its worker kept up. We give no
  highest rate for the worker: the median delay (21 s) is close to the longest (26 s), so the
  delay probably rose early and then stayed about level. With steady arrivals, one fixed limit
  does not explain that.
- **The database or the relay, at 200 staff.** The worker used only 11%, so it was mostly
  waiting. The database was at 98%, and the relay shares a busy web process.
- **The number of relays.** M-async has one active relay in total. MS has one per service that
  publishes events.

**M-async to MS: the effect of splitting.**

- Up to 50 staff, throughput and p95 cannot be told apart. MS used 24% more CPU at 50 staff.
- From 100 staff MS was slower and served less (20% less at 100 staff, 36% less at 200).
  [ADR-0012](0012-microservices-decomposition.md) discusses why.
- The invoice came 0.1 to 0.2 s later at the median.
- MS kept its audit delay below 1 s. This is **not** proof of a better audit design: at 100 and
  200 staff MS served fewer requests, so its worker received fewer events (8,271 against 10,457
  at 100 staff).

**When the audit worker stops** (one run each, 50 staff, 60 s): no request failed in either
version, and no event was lost. The events written before the worker's return were processed after
29.0 s in M-async and 29.3 s in MS. New events kept arriving, so the queue was first empty after
48.1 and 49.5 s.

After every measured run of M-async and MS, the check found no lost event, a valid hash chain, and
no missing or repeated invoice. M-sync has no outbox to compare with the log, so there only the
chain and missing invoices were checked. Both were in order.

## Consequences

- ✅ Requests no longer wait for the chain's lock, and the audit worker can stop for a while
  without failed requests.
- ⚠️ **The audit log can be minutes behind** under load. An auditor has to know that, and the
  backlog needs an alarm.
- ⚠️ **Delivery is at least once.** The worker ignores an event that it has already recorded.
- ⚠️ **The order is approximate.** A relay sends rows in the order in which it sees them
  committed. If the leading relay loses its lock connection, a second relay can start while the
  first finishes its batch, so events can arrive in a different order for a moment. Known
  follow-up: the new relay skips the rows that the first one holds (`skip_locked`). Waiting for
  them would close this gap. The code was left as it was measured.
- ⚠️ **Losing the broker's volume loses events until someone resends them.** The outbox has
  marked them as sent, and `/audit/verify` stays valid, because a missing entry breaks no hash.
  They can all be resent from the outbox. A transfer that arrives late still gives the right
  invoice while the stay is open ([ADR-0009](0009-billing-as-a-choreographed-saga.md)). An invoice
  that was issued without it stays wrong
  ([how to find those](../../README.md#if-the-brokers-volume-is-lost)).
- ⚠️ **Outbox rows are never deleted.** They hold patient ids and free-text reasons, such as why
  an admission was cancelled, so this is a second place that keeps such data. The table also
  grows with every event. A retention rule is missing. It would also limit how far back events
  can be resent.
- ⚠️ **Switching M-async back to M-sync by hand leaves unsent events waiting.** M-sync starts no
  relay, so these events get no audit entry until M-async runs again. Let the outbox and the
  queue empty before switching.
- ⚠️ **One billing error cannot be repaired by replaying.** If a transfer ends in the
  dead-letter queue and the discharge then succeeds, the stay is billed at the old ward type.
  Accepted: every ward type has a default price and no API call can delete one, so this needs
  manual damage to the database.
- ⚠️ **The log's protection has limits.** The table's owner can disable the trigger that blocks
  edits, and the trigger does not cover `TRUNCATE`. The hash chain reveals changed entries, but
  an emptied table has no chain left to check.

## Threats to validity

The list in [ADR-0012](0012-microservices-decomposition.md#threats-to-validity) applies. In
addition:

- The audit delay is slightly understated: it ends just before the entry commits.
- The delay runs carry a probe, which adds about 2 to 2.5 requests per second. It polls while an
  invoice is pending, so MS gets more of them. Speed figures therefore come only from the speed
  runs.
- M-async needed four attempts at its delay run. Three were over the limit for load from other
  programs. The tables use only the fourth; the text gives the others' median delays to show the
  spread.
- The faults were clean stops, not crashes, one run each.
