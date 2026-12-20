# ADR-0010: Import Synthea data through the service layer, synthetic only

- **Status:** Accepted
- **Date:** 2026-12-20
- **Builds on:** ADR-0004 (synthetic patient data only)

## Context

The load tests and the Phase 1 vs Phase 2 comparison need a realistic amount of
data: thousands of patients with plausible names, ages and genders, not
"Test Patient 1..1000". [Synthea](https://synthetichealth.github.io/synthea/)
generates whole synthetic life histories as FHIR R4 bundles, one JSON file per
patient, plus files of practitioners and hospitals.

Two questions: how the data gets in, and how to make sure only synthetic data
ever gets in.

## Decision

### 1. Through the service layer, not straight into the tables

`python -m hms.tools.synthea_import <folder>` maps each FHIR `Patient` to the same
`PatientCreate` model the API uses and calls `PatientService.register`. So every
imported record is:

- **validated** (birth date not in the future, gender from the FHIR value set,
  phone format);
- **duplicate-checked** by the same master-patient-index rule as a receptionist;
- **audited** as `PatientRegistered` by the actor `import.synthea`, in the same
  hash chain.

The event bus is built by the same `create_event_bus()` function as the API, so
the importer can never be wired differently from the running system.

Rejected: a bulk `COPY` into the tables. It would be about 10× faster, but it
would skip validation and the audit trail, and it would make the importer depend
on table layouts that Phase 2 splits across services.

### 2. A privacy guard, not just a convention

A `Patient` is imported only if it carries Synthea's own identifier
(`system = https://github.com/synthetichealth/synthea`). A well-formed FHIR
export from a real hospital system is **refused** and counted in the report.
This turns ADR-0004's policy into a check a test can prove.

### 3. Safe to re-run, tolerant of bad records

- Each file is its own transaction, and each patient a savepoint inside it, so
  one bad record skips only itself.
- Running the import twice adds nobody: the duplicate rule rejects the second copy.
- Synthea adds digits to names to keep them unique ("Amina123"); they are removed.
- Deceased patients are skipped by default (`--include-deceased` keeps them).
- The importer prints a report: imported, skipped by reason, and patients per second.

## Evidence

A real Synthea run (seed 42, `-p 1000`, 5 minutes to generate) produced 1,135 patient
files (1,000 alive, 135 deceased), 4.5 GB in total.

| Run | SQLite (trial) | PostgreSQL (dev database) |
|---|---|---|
| First import | 1,000 patients, 821 practitioners; 135 deceased skipped | same |
| Second import | nobody added | nobody added |
| Reading JSON | 59 s | 60 s |
| Registering 1,000 patients | 11 s (**≈90/s**) | 14 s (**≈70/s**) |
| Second run's duplicate checks | — | 7 s |
| Audit chain afterwards | — | valid, 1,017 entries, verified in 0.1 s |

PostgreSQL is slower than in-process SQLite here because every registration is a
network round trip and takes the audit chain's advisory lock. That lock serialises
all writers, and the Phase 1 load tests will measure what it costs under
concurrency.

- **Most of the time goes on reading files, not on the system.** Each file is a whole
  life history (about 4 MB on average), and only the `Patient` part is used. The report
  shows the two times separately, so the import speed isn't misread as the speed of
  the HMS itself.
- **The real data found a bug.** On the first attempt, the second import added one
  patient: *Óscar Araña*. The duplicate check lowercased the new name in Python
  ("óscar") and the stored name in SQL, and SQLite's `lower()` only folds A–Z. Both
  sides are now lowercased by the database, and a regression test covers accented
  names. Hand-written test data had never contained an accented capital letter.

## Consequences

- ✅ Imported data is indistinguishable from data entered through the API, so
  load tests exercise real behaviour, including the audit chain.
- ✅ The same importer works unchanged in Phase 2: it will call the Patients
  service instead of the module.
- ⚠️ Slower than a raw bulk load, because each patient takes a lock on the audit
  chain. That's acceptable for thousands of patients, and is itself a data point
  about the cost of a single, serialised audit log.
- ⚠️ Only demographics and practitioners are imported for now. Encounters,
  conditions and medications are left for when clinical modules exist.
- ⚠️ Synthea's names and distributions are US-based, while billing uses GBP and
  UK time. The report must mention this as a threat to validity.
