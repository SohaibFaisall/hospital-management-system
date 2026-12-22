"""The Synthea importer: mapping, the synthetic-only guard, idempotency and auditing."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from hms.modules.audit.models import AuditEntry
from hms.modules.patients.models import Patient
from hms.modules.scheduling.models import Practitioner
from hms.services.app import service_tables
from hms.shared.db import Base, Database
from hms.shared.outbox import OutboxMessage
from hms.tools.synthea_import import SYNTHEA_IDENTIFIER_SYSTEM, SyntheaImporter, main
from tests.conftest import drain_outbox_into_audit


def synthea_patient(
    given: str = "Amina123",
    family: str = "Khan456",
    birth_date: str = "1990-04-12",
    synthetic: bool = True,
    **extra: Any,
) -> dict[str, Any]:
    identifiers = [{"system": "http://hospital.example/mrn", "value": "12345"}]
    if synthetic:
        identifiers.append({"system": SYNTHEA_IDENTIFIER_SYSTEM, "value": f"uuid-{given}"})
    return {
        "resourceType": "Patient",
        "identifier": identifiers,
        "name": [
            {"use": "nickname", "given": ["Ami"]},
            {"use": "official", "prefix": ["Mrs."], "given": [given], "family": family},
        ],
        "gender": "female",
        "birthDate": birth_date,
        "telecom": [{"system": "phone", "value": "555-201-4471", "use": "home"}],
    } | extra


def practitioner(given: str = "Ali742", family: str = "Raza88") -> dict[str, Any]:
    return {
        "resourceType": "Practitioner",
        "name": [{"prefix": ["Dr."], "given": [given], "family": family}],
    }


def write_bundle(folder: Path, name: str, *resources: dict[str, Any]) -> None:
    bundle = {"resourceType": "Bundle", "type": "transaction"}
    bundle["entry"] = [{"resource": r} for r in resources]
    (folder / name).write_text(json.dumps(bundle), encoding="utf-8")


def run_import(client: TestClient, folder: Path, **options: Any):
    importer = SyntheaImporter(client.app.state.db, client.app.state.bus, **options)
    return importer.run(folder)


def patients_named(client: TestClient, name: str) -> list[dict]:
    return client.get("/patients", params={"q": name}).json()


def test_imports_a_synthea_patient_with_clean_names(client, tmp_path):
    write_bundle(tmp_path, "Amina_Khan.json", synthea_patient())

    report = run_import(client, tmp_path)

    assert report.patients_imported == 1
    (patient,) = patients_named(client, "khan")
    assert (patient["given_name"], patient["family_name"]) == ("Amina", "Khan")
    assert (patient["birth_date"], patient["gender"]) == ("1990-04-12", "female")
    assert patient["phone"] == "555-201-4471"


def test_refuses_patients_without_the_synthea_identifier(client, tmp_path):
    """Privacy guard: well-formed FHIR from a real system must never get in."""
    write_bundle(tmp_path, "real_export.json", synthea_patient(synthetic=False))

    report = run_import(client, tmp_path)

    assert report.patients_imported == 0
    assert report.skipped == {"not Synthea data (refused)": 1}
    assert patients_named(client, "khan") == []


def test_deceased_patients_are_skipped_unless_asked_for(client, tmp_path):
    write_bundle(tmp_path, "late.json", synthea_patient(deceasedDateTime="2020-01-01T00:00:00Z"))

    assert run_import(client, tmp_path).skipped == {"deceased": 1}
    assert run_import(client, tmp_path, include_deceased=True).patients_imported == 1


def test_one_bad_record_does_not_stop_the_rest(client, tmp_path):
    write_bundle(
        tmp_path,
        "mixed.json",
        synthea_patient(given="Future1", birth_date="2999-01-01"),
        synthea_patient(given="Hina2", family="Malik3"),
    )
    (tmp_path / "broken.json").write_text("{ not json", encoding="utf-8")

    report = run_import(client, tmp_path)

    assert report.patients_imported == 1
    assert report.skipped == {"invalid": 1, "unreadable file": 1}
    assert len(patients_named(client, "malik")) == 1


def test_running_the_import_twice_adds_nobody_new(client, tmp_path):
    write_bundle(tmp_path, "a.json", synthea_patient())
    write_bundle(tmp_path, "b.json", synthea_patient(given="Bilal9", family="Ahmed1"))

    first = run_import(client, tmp_path)
    second = run_import(client, tmp_path)

    assert first.patients_imported == 2
    assert second.patients_imported == 0
    assert second.skipped == {"possible duplicate": 2}


def test_practitioners_are_imported_once(client, tmp_path):
    write_bundle(tmp_path, "practitionerInformation1.json", practitioner(), practitioner())

    report = run_import(client, tmp_path)
    run_import(client, tmp_path)

    assert report.practitioners_imported == 1
    names = [p["full_name"] for p in client.get("/practitioners").json()]
    assert names == ["Dr. Ali Raza"]


def test_imported_patients_are_audited_as_the_importer(client, tmp_path):
    write_bundle(tmp_path, "a.json", synthea_patient())
    run_import(client, tmp_path)
    (patient,) = patients_named(client, "khan")

    drain_outbox_into_audit(client.app)
    trail = client.get("/audit", params={"subject_id": patient["id"]}).json()

    assert [(e["event_name"], e["actor"]) for e in trail] == [
        ("PatientRegistered", "import.synthea")
    ]
    assert client.get("/audit/verify").json()["valid"] is True


def test_limit_stops_after_enough_patients(client, tmp_path):
    for i in range(5):
        write_bundle(tmp_path, f"p{i}.json", synthea_patient(given=f"Person{i}x", family="Lim"))

    report = SyntheaImporter(client.app.state.db, client.app.state.bus).run(tmp_path, limit=2)

    assert report.patients_imported == 2


def test_only_practitioners_skips_patients(client, tmp_path):
    write_bundle(tmp_path, "Amina_Khan.json", synthea_patient(), practitioner())

    report = run_import(client, tmp_path, only="practitioners")

    assert report.patients_imported == 0
    assert report.practitioners_imported > 0
    assert patients_named(client, "khan") == []


def test_only_patients_skips_practitioners(client, tmp_path):
    write_bundle(tmp_path, "Amina_Khan.json", synthea_patient(), practitioner())

    report = run_import(client, tmp_path, only="patients")

    assert report.patients_imported == 1
    assert report.practitioners_imported == 0


# --- Into a service's own database (`--service`) ----------------------------------


def service_database(tmp_path: Path, service: str, monkeypatch) -> Database:
    """A database holding only that service's tables, so a subscriber that does not belong
    there (the audit log, billing) fails for want of its table."""
    url = f"sqlite:///{(tmp_path / f'hms_{service}').as_posix()}"
    database = Database(url)
    tables = [Base.metadata.tables[name] for name in service_tables(service)]
    Base.metadata.create_all(database.engine, tables=tables)
    monkeypatch.setenv("HMS_DATABASE_URL", url)
    return database


def routing_keys(database: Database) -> list[str]:
    with database.session_factory() as session:
        return list(session.scalars(select(OutboxMessage.routing_key)))


def count(database: Database, model: type) -> int:
    with database.session_factory() as session:
        return session.scalar(select(func.count()).select_from(model))


@pytest.fixture
def source(tmp_path: Path) -> Path:
    folder = tmp_path / "fhir"
    folder.mkdir()
    write_bundle(folder, "Amina_Khan.json", synthea_patient(), practitioner())
    write_bundle(folder, "practitioner.json", practitioner("Sara", "Malik"))
    return folder


@pytest.mark.parametrize("audit_mode", ["sync", "async"])
def test_patients_service_import_writes_to_its_own_outbox(
    tmp_path, source, monkeypatch, audit_mode
):
    database = service_database(tmp_path, "patients", monkeypatch)
    monkeypatch.setenv("HMS_AUDIT_MODE", audit_mode)  # the monolith's setting: no effect

    assert main(["--service", "patients", str(source)]) == 0

    assert routing_keys(database) == ["patients.PatientRegistered"]
    assert count(database, Patient) == 1
    database.engine.dispose()


def test_scheduling_service_import_loads_only_practitioners(tmp_path, source, monkeypatch):
    database = service_database(tmp_path, "scheduling", monkeypatch)

    assert main(["--service", "scheduling", str(source)]) == 0

    assert count(database, Practitioner) == 1  # from Synthea's practitioner file
    assert routing_keys(database) == []  # adding a practitioner publishes no event
    database.engine.dispose()


@pytest.mark.parametrize(
    ("service", "only"), [("patients", "practitioners"), ("scheduling", "patients")]
)
def test_a_service_cannot_import_the_other_services_records(source, service, only, capsys):
    with pytest.raises(SystemExit):
        main(["--service", service, "--only", only, str(source)])

    assert f"--service {service}" in capsys.readouterr().err


@pytest.mark.parametrize("target", ["hms", "hms_scheduling", "hms_patients?dbname=hms"])
def test_a_service_import_into_a_database_that_is_not_its_own_is_refused(
    source, tmp_path, monkeypatch, capsys, target
):
    """`.env.example` points HMS_DATABASE_URL at the monolith's `hms`: a run on the host
    must not write there."""
    monkeypatch.chdir(tmp_path)  # no .env here
    # Port 1 answers nothing, so a regressed guard fails to connect and touches no data.
    monkeypatch.setenv("HMS_DATABASE_URL", f"postgresql+psycopg://hms:s3cret@127.0.0.1:1/{target}")

    with pytest.raises(SystemExit) as refused:
        main(["--service", "patients", str(source)])

    error = capsys.readouterr().err
    assert refused.value.code != 0
    assert "Refusing" in error and "_patients" in error
    assert "s3cret" not in error


def test_without_a_service_the_monoliths_import_is_unchanged(tmp_path, source, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'mono.db').as_posix()}"
    database = Database(url)
    database.create_schema()
    monkeypatch.setenv("HMS_DATABASE_URL", url)
    monkeypatch.setenv("HMS_AUDIT_MODE", "sync")

    assert main([str(source)]) == 0

    assert count(database, AuditEntry) == 1  # audited in the importer's own transaction
    assert routing_keys(database) == []
    database.engine.dispose()
