from datetime import date, timedelta

import pytest

from tests.conftest import drain_outbox_into_audit, register_patient


def test_register_assigns_id_and_mrn(client):
    patient = register_patient(client)

    assert patient["mrn"].startswith("MRN-")
    assert patient["given_name"] == "Amina"
    assert patient["created_at"].endswith("Z") or patient["created_at"].endswith("+00:00")


def test_duplicate_detection_handles_accented_names(client):
    """Found by the Synthea import: "Óscar Araña" was registered twice on SQLite."""
    patient = {"given_name": "Óscar", "family_name": "Araña", "birth_date": "1999-10-22"}
    register_patient(client, **patient)

    response = client.post("/patients", json=patient | {"gender": "male"})

    assert response.status_code == 409


def test_duplicate_registration_is_rejected_case_insensitively(client):
    first = register_patient(client)

    response = client.post(
        "/patients",
        json={
            "given_name": "  amina ",
            "family_name": "KHAN",
            "birth_date": "1990-04-12",
            "gender": "female",
        },
    )

    assert response.status_code == 409
    assert first["mrn"] in response.json()["detail"]


def test_same_name_different_birth_date_is_allowed(client):
    register_patient(client)
    register_patient(client, birth_date="1991-04-12")


def test_birth_date_in_future_is_rejected(client):
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    response = client.post(
        "/patients",
        json={"given_name": "A", "family_name": "B", "birth_date": tomorrow, "gender": "male"},
    )
    assert response.status_code == 422


def test_invalid_gender_is_rejected(client):
    response = client.post(
        "/patients",
        json={"given_name": "A", "family_name": "B", "birth_date": "2000-01-01", "gender": "x"},
    )
    assert response.status_code == 422


def test_get_patient(client):
    patient = register_patient(client)

    response = client.get(f"/patients/{patient['id']}")

    assert response.status_code == 200
    assert response.json() == patient


def test_get_unknown_patient_returns_404(client):
    response = client.get("/patients/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"] == "NotFoundError"


def test_search_by_name_and_mrn(client):
    amina = register_patient(client)
    register_patient(client, given_name="Bilal", family_name="Ahmed", gender="male")

    by_name = client.get("/patients", params={"q": "kha"}).json()
    by_mrn = client.get("/patients", params={"q": amina["mrn"]}).json()

    assert [p["id"] for p in by_name] == [amina["id"]]
    assert [p["id"] for p in by_mrn] == [amina["id"]]


def test_fhir_export(client):
    patient = register_patient(client)

    resource = client.get(f"/patients/{patient['id']}/fhir").json()

    assert resource["resourceType"] == "Patient"
    assert resource["identifier"][0]["value"] == patient["mrn"]
    assert resource["name"][0] == {"use": "official", "family": "Khan", "given": ["Amina"]}
    assert resource["gender"] == "female"
    assert resource["birthDate"] == "1990-04-12"
    assert resource["telecom"][0]["value"] == "+92 300 1234567"


# --- Emergency contact ---------------------------------------------------------

CONTACT = {"emergency_contact_name": "Bilal Khan", "emergency_contact_phone": "+92 300 7654321"}


def test_an_emergency_contact_is_stored_and_returned(client):
    patient = register_patient(client, **CONTACT)

    record = client.get(f"/patients/{patient['id']}").json()

    assert {key: record[key] for key in CONTACT} == CONTACT


def test_the_emergency_contact_is_optional(client):
    patient = register_patient(client)

    assert patient["emergency_contact_name"] is None
    assert patient["emergency_contact_phone"] is None


@pytest.mark.parametrize(
    "contact",
    [
        {"emergency_contact_name": "Bilal Khan"},
        {"emergency_contact_phone": "+92 300 7654321"},
        {"emergency_contact_name": "  ", "emergency_contact_phone": "+92 300 7654321"},
        {"emergency_contact_name": "Bilal Khan", "emergency_contact_phone": "call me"},
    ],
)
def test_half_or_malformed_contacts_are_rejected(client, contact):
    patient = {"given_name": "Amina", "family_name": "Khan", "birth_date": "1990-04-12"}

    response = client.post("/patients", json=patient | {"gender": "female"} | contact)

    assert response.status_code == 422


def test_the_emergency_contact_is_in_no_event_and_not_in_the_fhir_export(client):
    patient = register_patient(client, **CONTACT)
    exported = client.get(f"/patients/{patient['id']}/fhir").text
    drain_outbox_into_audit(client.app)

    trail = client.get("/audit", params={"subject_id": patient["id"]}).text

    assert "PatientRegistered" in trail
    assert "Bilal" not in trail and "7654321" not in trail
    assert "Bilal" not in exported and "7654321" not in exported
