# Phase 3, part 1: change effort (design)

**Status:** waiting for approval · **Date:** 2026-12-23 · **Base commit:** `27a8c73`

## Why

The research question asks how a modular monolith and microservices compare in the effort needed
to change them. Every other part of it has a measured answer. This part answers the last one, for
a portfolio project that supports a master's application. The other parts of Phase 3 (crash tests,
monitoring, report) get their own designs.

**Goals:** a small, honest comparison whose rules are fixed before any feature is written.

**Not goals:** hours of work (one author writes both versions, so they would say little about a
team), team independence, a general claim about microservices.

**It fails if** the counting rules are changed after the results are known, or if one version is
tidied up on the way.

## Approaches

| Approach | Trade-off |
|---|---|
| **A. Three features with growing reach (chosen)** | Shows where the versions start to differ; three small builds |
| B. One feature | Quicker, but the result depends on which feature is picked |
| C. Past commits only | Almost free, but those changes were not chosen for a fair comparison |

## The three features

Each starts from the base commit, on its own branch, and has no other changes in it.

**1. Emergency contact (inside one module).** `POST /patients` accepts an optional
`emergency_contact_name` and `emergency_contact_phone`: both or neither, otherwise 422. The phone
follows the same rule as `phone`. `GET /patients/{id}` returns them. They appear in no event, no
log and not in the FHIR export.

**2. Emergency admission fee (one module tells another).** `POST /admissions` accepts `emergency`
(default `false`), which is stored and returned. `PatientAdmitted` carries it, with the default
`False`, so that older stored messages can still be read. Billing adds a second charge line on
admission, tariff `EMERGENCY`, "Emergency admission fee", 15 000 pence, which both migrations seed.
A cancelled admission still owes nothing.

**3. No booking while in hospital (one module asks another).** `POST /appointments` answers 409,
"Patient is currently admitted", if the patient has an active admission. The question goes through
the `Directory` port. In the microservices, Scheduling asks Admissions over HTTP, on a new internal
route with the same time limit and rules as the existing ones. If Admissions gives no clear answer,
the booking is refused with 503.

This rule is simpler than a real hospital's, where follow-ups are often booked during a stay. It is
here because it needs an immediate answer.

## What is recorded

For each feature:

1. **Files and lines** added and removed (`git diff --numstat`), split into production code,
   migrations and configuration, and tests.
2. **Contracts changed:** public API, events, internal routes.
3. **Databases** that need a migration.
4. **Processes** that must be updated, for M-sync, M-async and MS, and the order that is safe.
5. **New ways to fail** while running.

### Counting rules

- Three commits per feature, in this order: **shared** (needed by both versions), **monolith only**,
  **microservices only**. The effort of a version is shared plus its own commit.
- A line is "only" for one version if the other version still passes all tests for the feature
  without it. A line in a shared file follows the same rule.
- M-sync and M-async have the same code. They differ only in point 4.
- No refactoring, and no reformatting of lines that the feature does not need.
- Documentation is not counted.
- If a feature turns out to need more than this design says, it is built, and the reason is noted.

### Update order, tested in Docker

Two images are built, before and after the feature. Features 2 and 3 are tested once in each update
order, for MS and, where it has two processes, M-async. Services that the design says can stay on
the old image do stay on it. Each check sends a few requests and then counts failed requests, dead
letters and wrong invoices. For feature 3, Admissions is also stopped once, to see what happens to
bookings.

The containers use only the databases for measurements. The `hms`, `hms_test` and `hms_demo` data
is not touched, and `docker compose down -v` is never run.

## What I expect, written before building

| Feature | Lines | Processes to update in MS | Order matters? |
|---|---|---|---|
| 1 | about equal | 1 (`patients`) | no |
| 2 | about equal | 3 (`admissions`, `billing-worker`, `ms-audit-worker`) and Billing's database | **yes:** the tariff, then both workers, then `admissions`. An older worker rejects an unknown field, so the message becomes a dead letter |
| 3 | MS clearly more | 2 (`scheduling`, `admissions`) | **yes:** `admissions` first, or bookings answer 503 |

Two more expectations:

- In M-async, feature 2 has the same trap between the monolith and its audit worker. If so, the cause
  is the message broker, not the split.
- Feature 3 makes Admissions and Scheduling need each other while running: Admissions already asks
  Scheduling whether a practitioner exists.

Wrong expectations are reported as wrong.

## Limits to state with the result

- Both versions share one repository and the same module code. That keeps the comparison fair, but it
  **understates** the effort for microservices with separate repositories and teams.
- One author, who also wrote both versions and this prediction.
- Three features, chosen to have different reach. They are examples, not a sample of real changes.

## My calls, open to correction

- **The features are not merged into `main`.** Feature 3 would refuse some bookings in the load test,
  so `main` would no longer match the measured results. The three branches are the evidence.
- The result is written up in `ADR-0014`, with a short summary in the README and the evaluation table
  in `docs/architecture/overview.md`.
- After all three are built, an independent reviewer checks how the lines were sorted.

## Left to the builder

Names of internal functions and tests, and how the update-order checks are scripted.
