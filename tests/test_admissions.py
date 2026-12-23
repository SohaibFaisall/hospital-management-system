from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import add_practitioner, drain_outbox_into_audit, register_patient


def create_ward(client: TestClient, code: str = "W1", beds: int = 2, **overrides: Any) -> dict:
    body = {"code": code, "name": "General Ward", "ward_type": "general"} | overrides
    response = client.post("/wards", json=body)
    assert response.status_code == 201, response.text
    ward = response.json()
    ward["beds"] = [
        client.post(f"/wards/{ward['id']}/beds", json={"label": f"B{i + 1}"}).json()
        for i in range(beds)
    ]
    return ward


def admit(client: TestClient, patient_id: str, bed_id: str, **overrides: Any):
    body = {"patient_id": patient_id, "bed_id": bed_id, "reason": "Pneumonia"} | overrides
    return client.post("/admissions", json=body)


def bed_status(client: TestClient, ward: dict, bed_id: str) -> str:
    beds = client.get(f"/wards/{ward['id']}/beds").json()
    return next(b["status"] for b in beds if b["id"] == bed_id)


# --- Wards and beds ------------------------------------------------------------


def test_ward_census_counts_beds_by_status(client):
    ward = create_ward(client, beds=3)
    patient = register_patient(client)
    admit(client, patient["id"], ward["beds"][0]["id"])

    census = client.get("/wards").json()[0]["census"]

    assert census == {
        "total": 3,
        "available": 2,
        "occupied": 1,
        "cleaning": 0,
        "out_of_service": 0,
        "occupancy_rate": 0.333,
    }


def test_duplicate_ward_code_and_bed_label_are_rejected(client):
    ward = create_ward(client, code="icu", beds=1)
    assert ward["code"] == "ICU"

    assert (
        client.post("/wards", json={"code": "ICU", "name": "x", "ward_type": "icu"}).status_code
        == 409
    )
    assert client.post(f"/wards/{ward['id']}/beds", json={"label": "b1"}).status_code == 409


# --- Admit ---------------------------------------------------------------------


def test_admission_occupies_the_bed_and_records_the_movement(client):
    ward = create_ward(client)
    patient = register_patient(client)
    doctor = add_practitioner(client)
    bed_id = ward["beds"][0]["id"]

    response = admit(client, patient["id"], bed_id, attending_practitioner_id=doctor["id"])

    assert response.status_code == 201, response.text
    admission = response.json()
    assert admission["status"] == "admitted"
    assert admission["current_bed_id"] == bed_id
    assert [m["bed_id"] for m in admission["movements"]] == [bed_id]
    assert admission["movements"][0]["ended_at"] is None
    assert bed_status(client, ward, bed_id) == "occupied"


def test_cannot_admit_into_an_occupied_bed(client):
    ward = create_ward(client)
    bed_id = ward["beds"][0]["id"]
    admit(client, register_patient(client)["id"], bed_id)

    other = register_patient(client, given_name="Bilal", birth_date="1985-02-02")
    response = admit(client, other["id"], bed_id)

    assert response.status_code == 409
    assert "occupied" in response.json()["detail"]


def test_patient_cannot_be_admitted_twice(client):
    ward = create_ward(client)
    patient = register_patient(client)
    admit(client, patient["id"], ward["beds"][0]["id"])

    response = admit(client, patient["id"], ward["beds"][1]["id"])

    assert response.status_code == 409
    assert response.json()["detail"] == "Patient is already admitted"


def test_admission_validates_patient_practitioner_and_bed(client):
    ward = create_ward(client)
    patient = register_patient(client)
    bed_id = ward["beds"][0]["id"]

    assert admit(client, "no-such-patient", bed_id).status_code == 404
    assert admit(client, patient["id"], "no-such-bed").status_code == 404
    missing_doctor = admit(client, patient["id"], bed_id, attending_practitioner_id="nobody")
    assert missing_doctor.status_code == 404
    # Nothing was half-done by the failed attempts.
    assert bed_status(client, ward, bed_id) == "available"


# --- Transfer ------------------------------------------------------------------


def test_transfer_moves_patient_and_sends_old_bed_to_cleaning(client):
    ward = create_ward(client)
    patient = register_patient(client)
    first, second = (b["id"] for b in ward["beds"])
    admission = admit(client, patient["id"], first).json()

    response = client.post(
        f"/admissions/{admission['id']}/transfer",
        json={"to_bed_id": second, "reason": "Needs isolation"},
    )

    assert response.status_code == 200, response.text
    moved = response.json()
    assert moved["current_bed_id"] == second
    assert [m["bed_id"] for m in moved["movements"]] == [first, second]
    assert moved["movements"][0]["ended_at"] is not None
    assert moved["movements"][1]["ended_at"] is None
    assert bed_status(client, ward, first) == "cleaning"
    assert bed_status(client, ward, second) == "occupied"


def test_transfer_needs_an_available_different_bed(client):
    ward = create_ward(client)
    first, second = (b["id"] for b in ward["beds"])
    admission = admit(client, register_patient(client)["id"], first).json()
    admit(client, register_patient(client, given_name="Sara")["id"], second)
    url = f"/admissions/{admission['id']}/transfer"

    same_bed = client.post(url, json={"to_bed_id": first, "reason": "x"})
    taken_bed = client.post(url, json={"to_bed_id": second, "reason": "x"})

    assert same_bed.status_code == 422
    assert taken_bed.status_code == 409


# --- Discharge -----------------------------------------------------------------


def test_discharge_frees_the_bed_for_cleaning_then_readmission(client):
    ward = create_ward(client, beds=1)
    patient = register_patient(client)
    bed_id = ward["beds"][0]["id"]
    admission = admit(client, patient["id"], bed_id).json()

    response = client.post(
        f"/admissions/{admission['id']}/discharge",
        json={"disposition": "home", "summary": "Recovered well"},
    )

    assert response.status_code == 200, response.text
    discharged = response.json()
    assert discharged["status"] == "discharged"
    assert discharged["disposition"] == "home"
    assert discharged["discharged_at"] is not None
    assert discharged["movements"][-1]["ended_at"] is not None
    assert bed_status(client, ward, bed_id) == "cleaning"

    # A bed being cleaned can't take a patient; once cleaned it can,
    # and the same patient may be admitted again.
    assert admit(client, patient["id"], bed_id).status_code == 409
    client.post(f"/beds/{bed_id}/status", json={"status": "available"})
    assert admit(client, patient["id"], bed_id).status_code == 201


def test_cannot_discharge_or_transfer_a_discharged_admission(client):
    ward = create_ward(client)
    admission = admit(client, register_patient(client)["id"], ward["beds"][0]["id"]).json()
    url = f"/admissions/{admission['id']}"
    client.post(f"{url}/discharge", json={"disposition": "home"})

    again = client.post(f"{url}/discharge", json={"disposition": "home"})
    transfer = client.post(
        f"{url}/transfer", json={"to_bed_id": ward["beds"][1]["id"], "reason": "x"}
    )

    assert again.status_code == 422
    assert transfer.status_code == 422


# --- Bed housekeeping ----------------------------------------------------------


def test_bed_status_follows_the_housekeeping_rules(client):
    ward = create_ward(client, beds=2)
    free, taken = (b["id"] for b in ward["beds"])
    admit(client, register_patient(client)["id"], taken)

    def set_status(bed_id: str, status: str) -> int:
        return client.post(f"/beds/{bed_id}/status", json={"status": status}).status_code

    assert set_status(free, "out_of_service") == 200
    assert set_status(free, "cleaning") == 422  # must come back into service first
    assert set_status(free, "available") == 200
    assert set_status(taken, "available") == 422  # occupied: only discharge/transfer
    assert client.post(f"/beds/{free}/status", json={"status": "occupied"}).status_code == 422


# --- Queries and audit ---------------------------------------------------------


def test_list_admissions_filters_by_status_and_ward(client):
    icu = create_ward(client, code="ICU", ward_type="icu", beds=1)
    general = create_ward(client, code="GEN", beds=1)
    in_icu = admit(client, register_patient(client)["id"], icu["beds"][0]["id"]).json()
    in_general = admit(
        client, register_patient(client, given_name="Omar")["id"], general["beds"][0]["id"]
    ).json()
    client.post(f"/admissions/{in_general['id']}/discharge", json={"disposition": "home"})

    active = client.get("/admissions", params={"status": "admitted"}).json()
    icu_only = client.get("/admissions", params={"ward_id": icu["id"]}).json()

    assert [a["id"] for a in active] == [in_icu["id"]]
    assert [a["id"] for a in icu_only] == [in_icu["id"]]


def test_inpatient_journey_lands_in_the_patient_audit_trail(client):
    ward = create_ward(client)
    patient = register_patient(client)
    first, second = (b["id"] for b in ward["beds"])
    admission = admit(client, patient["id"], first).json()
    client.post(
        f"/admissions/{admission['id']}/transfer", json={"to_bed_id": second, "reason": "x"}
    )
    client.post(f"/admissions/{admission['id']}/discharge", json={"disposition": "home"})

    drain_outbox_into_audit(client.app)
    trail = client.get("/audit", params={"subject_id": patient["id"]}).json()

    # Newest first. Billing's invoice follows the discharge that caused it.
    assert [e["event_name"] for e in trail] == [
        "InvoiceIssued",
        "PatientDischarged",
        "PatientTransferred",
        "PatientAdmitted",
        "PatientRegistered",
    ]
    drain_outbox_into_audit(client.app)
    assert client.get("/audit/verify").json()["valid"] is True


def test_an_admission_is_an_emergency_only_when_marked(client):
    beds = [bed["id"] for bed in create_ward(client)["beds"]]
    amina = register_patient(client)["id"]
    bilal = register_patient(client, given_name="Bilal", gender="male")["id"]

    first = admit(client, amina, beds[0], emergency=True).json()
    second = admit(client, bilal, beds[1]).json()

    assert [first["emergency"], second["emergency"]] == [True, False]
    assert client.get(f"/admissions/{first['id']}").json()["emergency"] is True


def test_a_process_that_does_not_know_the_emergency_column_can_still_admit(client):
    """During an update, old code writes to a database that is already migrated."""
    bed_id = create_ward(client)["beds"][0]["id"]
    with client.app.state.db.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO admissions"
                " (id, patient_id, current_bed_id, status, reason, admitted_at)"
                " VALUES ('old', 'p1', :bed, 'admitted', 'Synthetic', CURRENT_TIMESTAMP)"
            ),
            {"bed": bed_id},
        )

    assert client.get("/admissions/old").json()["emergency"] is False
