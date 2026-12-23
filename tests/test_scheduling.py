from datetime import UTC, datetime, timedelta, timezone

import pytest

from tests.conftest import add_practitioner, register_patient, tomorrow_at
from tests.test_admissions import admit, create_ward


def book(client, patient_id, practitioner_id, start, minutes=15):
    return client.post(
        "/appointments",
        json={
            "patient_id": patient_id,
            "practitioner_id": practitioner_id,
            "start_at": start.isoformat(),
            "duration_minutes": minutes,
            "reason": "Chest pain follow-up",
        },
    )


def test_book_appointment(client):
    patient = register_patient(client)
    doctor = add_practitioner(client)
    start = tomorrow_at(9)

    response = book(client, patient["id"], doctor["id"], start, minutes=30)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "booked"
    assert datetime.fromisoformat(body["start_at"]) == start
    assert datetime.fromisoformat(body["end_at"]) == start + timedelta(minutes=30)


def test_start_time_is_normalised_to_utc(client):
    patient = register_patient(client)
    doctor = add_practitioner(client)
    pakistan = timezone(timedelta(hours=5))
    start_pkt = tomorrow_at(9).astimezone(pakistan)

    body = book(client, patient["id"], doctor["id"], start_pkt).json()

    assert datetime.fromisoformat(body["start_at"]) == start_pkt
    assert datetime.fromisoformat(body["start_at"]).utcoffset() == timedelta(0)


def test_naive_start_time_is_rejected(client):
    patient = register_patient(client)
    doctor = add_practitioner(client)

    response = book(client, patient["id"], doctor["id"], tomorrow_at(9).replace(tzinfo=None))

    assert response.status_code == 422


def test_practitioner_cannot_be_double_booked(client):
    doctor = add_practitioner(client)
    first = register_patient(client)
    second = register_patient(client, given_name="Bilal", gender="male")
    assert book(client, first["id"], doctor["id"], tomorrow_at(9), minutes=30).status_code == 201

    overlapping = book(client, second["id"], doctor["id"], tomorrow_at(9, 15))

    assert overlapping.status_code == 409
    assert "Practitioner" in overlapping.json()["detail"]


def test_back_to_back_appointments_are_allowed(client):
    doctor = add_practitioner(client)
    first = register_patient(client)
    second = register_patient(client, given_name="Bilal", gender="male")
    assert book(client, first["id"], doctor["id"], tomorrow_at(9), minutes=15).status_code == 201

    assert book(client, second["id"], doctor["id"], tomorrow_at(9, 15)).status_code == 201


def test_patient_cannot_be_in_two_places_at_once(client):
    patient = register_patient(client)
    cardiologist = add_practitioner(client)
    dermatologist = add_practitioner(client, full_name="Dr. Sara Malik", specialty="Dermatology")
    assert book(client, patient["id"], cardiologist["id"], tomorrow_at(10)).status_code == 201

    response = book(client, patient["id"], dermatologist["id"], tomorrow_at(10, 5))

    assert response.status_code == 409
    assert "Patient" in response.json()["detail"]


def test_cannot_book_in_the_past(client):
    patient = register_patient(client)
    doctor = add_practitioner(client)

    response = book(client, patient["id"], doctor["id"], datetime.now(UTC) - timedelta(hours=1))

    assert response.status_code == 422
    assert response.json()["error"] == "BusinessRuleError"


def test_unknown_patient_or_practitioner_returns_404(client):
    patient = register_patient(client)
    doctor = add_practitioner(client)

    assert book(client, "missing", doctor["id"], tomorrow_at(9)).status_code == 404
    assert book(client, patient["id"], "missing", tomorrow_at(9)).status_code == 404


def test_cancelled_slot_can_be_rebooked(client):
    patient = register_patient(client)
    doctor = add_practitioner(client)
    appointment = book(client, patient["id"], doctor["id"], tomorrow_at(11)).json()

    cancel = client.post(
        f"/appointments/{appointment['id']}/cancel", json={"reason": "Patient request"}
    )

    assert cancel.status_code == 200
    assert cancel.json()["status"] == "cancelled"
    assert cancel.json()["cancellation_reason"] == "Patient request"
    assert book(client, patient["id"], doctor["id"], tomorrow_at(11)).status_code == 201


def test_cannot_cancel_twice(client):
    patient = register_patient(client)
    doctor = add_practitioner(client)
    appointment = book(client, patient["id"], doctor["id"], tomorrow_at(11)).json()
    url = f"/appointments/{appointment['id']}/cancel"
    client.post(url, json={"reason": "first"})

    response = client.post(url, json={"reason": "second"})

    assert response.status_code == 422


def test_list_practitioner_day(client):
    patient = register_patient(client)
    other = register_patient(client, given_name="Bilal", gender="male")
    doctor = add_practitioner(client)
    book(client, patient["id"], doctor["id"], tomorrow_at(14))
    book(client, other["id"], doctor["id"], tomorrow_at(9))

    response = client.get(
        "/appointments",
        params={"practitioner_id": doctor["id"], "day": tomorrow_at(0).date().isoformat()},
    )

    starts = [datetime.fromisoformat(a["start_at"]) for a in response.json()]
    assert starts == [tomorrow_at(9), tomorrow_at(14)]


# --- Patients in hospital --------------------------------------------------------


def test_a_patient_in_hospital_cannot_be_booked(client):
    patient = register_patient(client)
    doctor = add_practitioner(client)
    bed = create_ward(client)["beds"][0]
    assert admit(client, patient["id"], bed["id"]).status_code == 201

    response = book(client, patient["id"], doctor["id"], tomorrow_at(9))

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Patient is currently admitted"


@pytest.mark.parametrize(
    ("ending", "body"),
    [("discharge", {"disposition": "home"}), ("cancel", {"reason": "Entered in error"})],
)
def test_a_patient_can_be_booked_again_after_the_stay(client, ending, body):
    patient = register_patient(client)
    doctor = add_practitioner(client)
    bed = create_ward(client)["beds"][0]
    stay = admit(client, patient["id"], bed["id"]).json()
    ended = client.post(f"/admissions/{stay['id']}/{ending}", json=body)
    assert ended.status_code == 200, ended.text

    response = book(client, patient["id"], doctor["id"], tomorrow_at(9))

    assert response.status_code == 201, response.text
