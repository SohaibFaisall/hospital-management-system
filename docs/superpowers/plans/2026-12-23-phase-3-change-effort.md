# Change-Effort Comparison Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build three small features in both versions, and compare the change effort by rules that were fixed first.

**Architecture:** Each feature is one branch from the base commit with exactly three commits (shared, monolith only, microservices only). A counting script reads those commits. A second script updates a running Docker stack one process at a time and records what breaks. Tools and write-up live on `feature/phase-3-change-effort`.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy 2, Alembic, pytest, ruff, Docker Compose, RabbitMQ, PostgreSQL 17.

**Spec:** `docs/superpowers/specs/2026-12-23-phase-3-change-effort-design.md`

## Global Constraints

- Base commit of every feature branch: `27a8c73`. Branches: `effort/1-emergency-contact`, `effort/2-emergency-fee`, `effort/3-no-booking-while-admitted`. They are never merged into `main`.
- Each effort branch ends with exactly three commits on the base, in this order. Subjects start with `[shared]`, `[monolith]`, `[microservices]`. An empty part is an empty commit (`--allow-empty`). Later corrections are folded into the commit they belong to.
- A line is "only" for one version if the other version still passes all tests for the feature without it. `migrations/` is therefore always `[monolith]` and `migrations_services/` always `[microservices]`.
- No refactoring and no reformatting of lines the feature does not need. No documentation on the effort branches.
- Tests come first and must be seen to fail.
- PostgreSQL tests may only use `hms_test`. **Before leaving an effort branch**, with `HMS_DATABASE_URL` set to `hms_test`, run `alembic downgrade d4a9e6b15c83`: the other branches do not know the new revision.
- Never touch the databases `hms`, `hms_demo`, `postgres`. Never run `docker compose down -v`. Leave the demo server on port 8000 running.
- Before the first Docker run: `docker tag hms:dev hms:measured`. After the last one: `docker tag hms:measured hms:dev`.
- Synthetic data only. No names of installed programs and no personal paths in committed files.
- Nothing is merged into `main` or pushed without the user's own OK.
- Commit messages end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.

## Review Focus

1. An event stored before feature 2 has no `emergency` field. It must decode as `False`, not become a dead letter. (Task 3)
2. An old Admissions process writes to a database that is already migrated. The insert must succeed. (Task 3)
3. An emergency admission delivered twice is charged one fee. (Task 3)
4. A patient whose stay was discharged or cancelled can be booked again. (Task 4)
5. A receptionist, who may not read admissions, can still book: the internal question must accept their token. (Task 4)

---

### Task 1: The counting script

**Files:**
- Create: `loadtests/change_effort.py`
- Test: `tests/test_change_effort.py`

**Interfaces:**
- Produces: `category(path: str) -> str` returning `"production"`, `"migrations and configuration"` or `"tests"`; `Count(files: int, added: int, removed: int)`; `count(numstat: str) -> dict[str, Count]`; command `python loadtests/change_effort.py <branch>...`, which prints one Markdown table per branch.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(("path", "expected"), [
    ("src/hms/modules/billing/service.py", "production"),
    ("migrations/versions/x.py", "migrations and configuration"),
    ("migrations_services/billing/versions/0002_x.py", "migrations and configuration"),
    ("compose.yaml", "migrations and configuration"),
    ("docker/gateway/ms.conf", "migrations and configuration"),
    ("tests/test_billing.py", "tests"),
])
def test_each_path_has_one_category(path, expected):
    assert category(path) == expected

def test_an_unexpected_file_is_refused_not_ignored():
    with pytest.raises(ValueError, match="docs/x.md"):
        category("docs/x.md")

def test_lines_and_files_are_added_up_per_category():
    assert count("3\t1\tsrc/hms/a.py\n2\t0\tsrc/hms/b.py\n5\t0\ttests/test_a.py\n") == {
        "production": Count(2, 5, 1), "tests": Count(1, 5, 0)}

def test_a_branch_without_exactly_the_three_parts_is_refused():
    with pytest.raises(ValueError, match="shared, monolith, microservices"):
        parts(["[shared] a", "[microservices] b"])
```

- [ ] **Step 2: Run** `pytest tests/test_change_effort.py`. Expected: FAIL, no module `change_effort`.
- [ ] **Step 3: Implement**, including `parts(subjects: list[str]) -> None`, which raises unless the subjects carry the three prefixes in order. Read commits with `git log --reverse 27a8c73..<branch>` and lines with `git show --numstat --format=`. Table rows: the three categories; columns: files and `+added −removed` for shared, monolith only, microservices only.
- [ ] **Step 4: Run** the same tests and `ruff check .`. Expected: PASS, clean.
- [ ] **Step 5: Commit** on `feature/phase-3-change-effort`.

---

### Task 2: Feature 1, emergency contact

**Files (branch `effort/1-emergency-contact`):**
- `[shared]` Modify: `src/hms/modules/patients/models.py`, `src/hms/modules/patients/schemas.py`; Test: `tests/test_patients.py`
- `[monolith]` Create: `migrations/versions/20261223_e1f0a3c5b7d9_emergency_contact.py` (down revision `d4a9e6b15c83`)
- `[microservices]` Create: `migrations_services/patients/versions/0002_emergency_contact.py` (down revision `0001`)

**Interfaces:**
- Produces: nullable columns and API fields `emergency_contact_name` (`String(100)`, 1 to 100 characters) and `emergency_contact_phone` (`String(20)`, the pattern of `phone`).

- [ ] **Step 1: Write the failing tests** in `tests/test_patients.py`

```python
CONTACT = {"emergency_contact_name": "Bilal Khan", "emergency_contact_phone": "+92 300 7654321"}

def test_an_emergency_contact_is_stored_and_returned(client):
    patient = register_patient(client, **CONTACT)
    record = client.get(f"/patients/{patient['id']}").json()
    assert {key: record[key] for key in CONTACT} == CONTACT

def test_the_emergency_contact_is_optional(client):
    patient = register_patient(client)
    assert patient["emergency_contact_name"] is None
    assert patient["emergency_contact_phone"] is None

@pytest.mark.parametrize("contact", [
    {"emergency_contact_name": "Bilal Khan"},
    {"emergency_contact_phone": "+92 300 7654321"},
    {"emergency_contact_name": "  ", "emergency_contact_phone": "+92 300 7654321"},
    {"emergency_contact_name": "Bilal Khan", "emergency_contact_phone": "call me"},
])
def test_half_or_malformed_contacts_are_rejected(client, contact):
    body = {"given_name": "Amina", "family_name": "Khan", "birth_date": "1990-04-12",
            "gender": "female"} | contact
    assert client.post("/patients", json=body).status_code == 422

def test_the_emergency_contact_is_in_no_event_and_not_in_the_fhir_export(client):
    patient = register_patient(client, **CONTACT)
    drain_outbox_into_audit(client.app)
    trail = client.get("/audit", params={"subject_id": patient["id"]}).text
    exported = client.get(f"/patients/{patient['id']}/fhir").text
    assert "Bilal" not in trail and "7654321" not in trail
    assert "Bilal" not in exported and "7654321" not in exported
```

- [ ] **Step 2: Run** `pytest tests/test_patients.py` on SQLite. Expected: the first three FAIL. The last one passes already: it guards against a leak.
- [ ] **Step 3: Implement** the shared part. "Both or neither" is a `model_validator(mode="after")` on `PatientCreate`. Run again. Expected: PASS. Commit `[shared]`.
- [ ] **Step 4: Add the monolith migration.** Run the full suite against PostgreSQL. Expected: only `tests/test_service_migrations.py` fails, for `patients`. Commit `[monolith]`.
- [ ] **Step 5: Add the service migration.** Run the full suite against PostgreSQL and RabbitMQ, and `ruff check .`. Expected: all PASS. Commit `[microservices]`.
- [ ] **Step 6: Downgrade `hms_test`** to `d4a9e6b15c83`.

---

### Task 3: Feature 2, emergency admission fee

**Files (branch `effort/2-emergency-fee`):**
- `[shared]` Modify: `src/hms/modules/admissions/{models,schemas,service,events}.py`, `src/hms/modules/billing/service.py`; Test: `tests/test_admissions.py`, `tests/test_billing.py`, `tests/test_event_codec.py`
- `[monolith]` Create: `migrations/versions/20261223_f2a1b4d6c8e0_emergency_admissions.py` (down revision `d4a9e6b15c83`); Test: `tests/test_billing.py`
- `[microservices]` Create: `migrations_services/admissions/versions/0002_emergency_admissions.py`, `migrations_services/billing/versions/0002_emergency_tariff.py`; Test: `tests/test_billing_worker.py`, `tests/test_service_migrations.py`

**Interfaces:**
- Produces: `emergency: bool` on `Admission` (not null, `server_default=false`), `AdmissionCreate` (default `False`), `AdmissionRead` and `PatientAdmitted` (default `False`); constant `EMERGENCY_FEE = "EMERGENCY"` with the default tariff `("Emergency admission fee", 15_000)`.

- [ ] **Step 1: Write the failing shared tests**

```python
# tests/test_admissions.py
def test_an_admission_is_marked_as_an_emergency_only_when_asked(client):
    beds = [bed["id"] for bed in create_ward(client)["beds"]]
    # first admission with emergency=True, second (another patient) without the field
    assert [first["emergency"], second["emergency"]] == [True, False]

# tests/test_event_codec.py
def test_an_admission_stored_before_the_emergency_field_still_decodes():
    # encode a PatientAdmitted, remove "emergency" from its payload, decode it again
    assert decoded.emergency is False

# tests/test_billing.py, with hand-made events and `deliver`
def test_an_emergency_admission_is_charged_a_second_fee(client):
    assert [(line["code"], line["amount_minor"]) for line in account["lines"]] == [
        ("ADMISSION", 25_000), ("EMERGENCY", 15_000)]

def test_an_emergency_admission_delivered_twice_is_charged_once(client):  # sync audit mode only
    assert account["total_minor"] == 40_000

def test_a_cancelled_emergency_admission_owes_nothing(client):
    assert (account["status"], account["total_minor"]) == ("void", 0)
```

Follow the existing helpers of each file (`create_ward`, `admit`, `deliver`, `account_for`) for the set-up lines.

- [ ] **Step 2: Run** the three files on SQLite. Expected: the new tests FAIL for the missing field or line.
- [ ] **Step 3: Implement** the shared part. `on_admitted` looks up the `EMERGENCY` tariff before it writes anything, so a missing tariff leaves no half-made account. Run again. Expected: PASS. Commit `[shared]`.
- [ ] **Step 4: Monolith.** Write a failing PostgreSQL test in `tests/test_billing.py`: an `INSERT INTO admissions` that omits `emergency` succeeds and stores `false`. Add the migration (column and tariff row; the downgrade removes both). Expected: only `tests/test_service_migrations.py` still fails. Commit `[monolith]`.
- [ ] **Step 5: Microservices.** Write failing tests: in `tests/test_billing_worker.py`, `ADMITTED` with `emergency=True`, then `DISCHARGED`, is invoiced at `25_000 + 15_000 + 2 * 40_000`; in `tests/test_service_migrations.py`, the same insert without `emergency` in the Admissions service's database stores `false`. Add both migrations. Run the full suite on PostgreSQL and RabbitMQ, and ruff. Expected: all PASS. Commit `[microservices]`.
- [ ] **Step 6: Downgrade `hms_test`** to `d4a9e6b15c83`.

If the worker test in Step 5 passes at once, that is a finding (the worker needs no code of its own). Keep the test and note it.

---

### Task 4: Feature 3, no booking while in hospital

**Files (branch `effort/3-no-booking-while-admitted`):**
- `[shared]` Create: `src/hms/modules/admissions/public.py`; Modify: `src/hms/shared/directory.py`, `src/hms/modules/scheduling/service.py`; Test: `tests/test_scheduling.py`
- `[monolith]` Modify: `src/hms/main.py`
- `[microservices]` Modify: `src/hms/config.py`, `src/hms/services/http_directory.py`, `src/hms/services/app.py`, `src/hms/services/admissions.py`, `src/hms/modules/admissions/api.py`; Test: `tests/test_directory.py`

**Interfaces:**
- Produces: `Directory.patient_is_admitted(session: Session, patient_id: str) -> bool`; `hms.modules.admissions.public.patient_is_admitted` with the same signature; setting `admissions_url: str = "http://admissions:8000"`; `HttpDirectory(patients_url, scheduling_url, admissions_url, timeout_seconds, token, ...)`; internal route `GET /internal/admitted-patients/{patient_id}/exists` answering `{"exists": bool}`, so the existing client method `_exists` works unchanged.

- [ ] **Step 1: Write the failing tests** in `tests/test_scheduling.py`

```python
def test_a_patient_in_hospital_cannot_be_booked(client):
    response = book(client, patient["id"], practitioner["id"], tomorrow_at(9))
    assert response.status_code == 409
    assert response.json()["detail"] == "Patient is currently admitted"

@pytest.mark.parametrize("ending", ["discharge", "cancel"])
def test_a_patient_can_be_booked_again_after_the_stay(client, ending):
    assert response.status_code == 201
```

- [ ] **Step 2: Run** on SQLite. Expected: the first FAILS with 201 instead of 409. The second passes already: it guards the end of the rule.
- [ ] **Step 3: Implement** the shared part: the check comes right after `patient_exists` and before the practitioner's row is locked. Commit `[shared]`. The monolith's booking tests fail at this commit, because nothing answers the new question yet; that is expected.
- [ ] **Step 4: Monolith.** Add the method to `LocalDirectory`. Run `pytest tests/test_scheduling.py`. Expected: PASS. Commit `[monolith]`.
- [ ] **Step 5: Write the failing service tests** in `tests/test_directory.py`: add the new route to `test_internal_existence_route` and `test_the_monolith_has_no_internal_routes`; extend the fake directories and the real-services test with an admitted patient (409), as a receptionist; and add

```python
def test_booking_with_admissions_down_gives_503_and_saves_nothing():
    assert response.status_code == 503
    assert rows(app, Appointment) == 0
```

- [ ] **Step 6: Implement** the microservices part. `HttpDirectory` gets a third thread pool and room for it (`3 * max_connections`). Run the full suite on PostgreSQL and RabbitMQ, and ruff. Expected: all PASS. Commit `[microservices]`.
- [ ] **Step 7: Check the sorting for all three branches.** On a detached checkout of `[shared]` plus only `[microservices]` (cherry-pick), the service tests for the feature pass. On `[shared]` plus only `[monolith]`, the monolith's pass. Move any line that breaks this rule, and note it.

---

### Task 5: Update order in Docker

**Files (branch `feature/phase-3-change-effort`):**
- Create: `loadtests/update_order.py`, `loadtests/results/<timestamp>-update-order/` (one JSON file per run and `summary.md`)
- Test: `tests/test_update_order.py`

**Interfaces:**
- Consumes: `prepare_stack.py` (fresh databases on the image tagged `hms:dev`), `stack.compose`, `stack.psql`, `prepare_stack.demo_token`.
- Produces: `SCENARIOS: dict[str, Scenario]`, where `Scenario` holds `feature: int`, `version: str`, `steps: tuple[Step, ...]`, and a `Step` is one migration, one updated process or one stopped process; command `python loadtests/update_order.py <scenario>`.

**The seven scenarios:**

| Name | Version | Steps after the start on the old images |
|---|---|---|
| `1-ms` | ms | migrate patients → `patients` |
| `2-ms-workers-first` | ms | migrate billing, admissions → `billing-worker` → `ms-audit-worker` → `admissions` |
| `2-ms-admissions-first` | ms | migrate billing, admissions → `admissions` → `billing-worker` → `ms-audit-worker` |
| `2-m-async-worker-first` | m-async | migrate → `audit-worker` → `monolith-async` |
| `2-m-async-monolith-first` | m-async | migrate → `monolith-async` → `audit-worker` |
| `3-ms-admissions-first` | ms | `admissions` → `scheduling` → stop `admissions` |
| `3-ms-scheduling-first` | ms | `scheduling` → `admissions` |

M-sync has one process, so there is no order to test. The same is true of M-async for features 1
and 3, which change neither its events nor its worker. `1-ms` is not in the spec: it is added to
check the prediction that one updated service is enough.

- [ ] **Step 1: Write failing tests** for the pure parts: every step names a process that exists in `compose.yaml` for its version; the two orders of a pair contain the same steps; `outcome(...)` reports a dead letter, a missing audit entry, a wrong invoice total and a failed request each as a problem, and none for a clean run.
- [ ] **Step 2: Implement.** One process is updated with a second Compose file that sets only its `image`, and `up -d --no-deps --no-build <process>`. Migrations run in a one-off container of the new image. After the start and after **every** step, send the feature's checks through the gateway and record status codes, both dead-letter queues, audit entries and invoice totals:
  - Feature 1: register one patient without and one with a contact, and read both.
  - Feature 2: one normal and one emergency stay, each admitted and discharged. A normal stay without a midnight costs 65 000 pence, an emergency one 80 000 once `admissions` is updated.
  - Feature 3: book for a patient who is not admitted, and for one who is.
- [ ] **Step 3: Run** the tests and ruff. Expected: PASS. Commit the script.
- [ ] **Step 4: Build the images** from the commits, not from the working folder: `git archive <ref> | docker build -t hms:effort-<n> -`, for the base (`hms:effort-base`) and the three branches. Tag `hms:dev` as `hms:measured`, then `hms:effort-base` as `hms:dev`.
- [ ] **Step 5: Run the seven scenarios**, each after a fresh `prepare_stack.py --version <version>`. A run that fails for a reason outside the experiment is repeated and noted.
- [ ] **Step 6: Restore** `hms:dev` from `hms:measured`, stop the application containers, and check that `hms` and `hms_demo` are unchanged (row counts of `audit_log` before and after).
- [ ] **Step 7: Commit** the results.

---

### Task 6: Review and write-up

**Files:**
- Create: `docs/adr/0014-change-effort.md`
- Modify: `README.md`, `docs/architecture/overview.md`, `loadtests/README.md`

- [ ] **Step 1: Independent check of the sorting.** A fresh reviewer gets the spec and the three branches, and judges for each commit whether every line is in the right part and nothing unneeded was changed. Corrections are folded in and the tests run again.
- [ ] **Step 2: Count** with `python loadtests/change_effort.py effort/1-emergency-contact effort/2-emergency-fee effort/3-no-booking-while-admitted`.
- [ ] **Step 3: Write ADR-0014:** the question, the rules, the three tables, contracts and databases changed, processes and safe order for M-sync, M-async and MS, new ways to fail, each prediction next to its result (right or wrong), and every limit from the spec. Name the commit IDs of the three branches.
- [ ] **Step 4: Update** the evaluation table ("Change effort: Done"), the README (short result, the roadmap, the ADR list) and the load-test guide (how to repeat it).
- [ ] **Step 5: Check** that every number in the documents matches a results file or the script's output, and that no committed file has a personal path or program name.
- [ ] **Step 6: Run** the full suite and ruff on `feature/phase-3-change-effort`. Expected: PASS. Commit.
- [ ] **Step 7: Stop and ask the user** about merging this branch into `main`, and about pushing it and the three effort branches.
