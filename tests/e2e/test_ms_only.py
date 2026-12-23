"""How the services behave when something is wrong (spec §7.5). The monolith has no such
states: a missing tariff refuses the admission, and there is no service to stop.

These tests stop containers and remove one tariff from the live `hms_billing` database.
Both are put back however a test ends."""

import json
import time
from urllib.parse import quote

import httpx
import pika
import pytest

from tests.e2e import support
from tests.e2e.conftest import booking, created, ok
from tests.e2e.support import eventually

BROKER_URL = "amqp://hms:hms_local_dev@127.0.0.1:5672/"  # compose.yaml's local broker
MANAGEMENT_API = "http://127.0.0.1:15672/api"
BROKER_LOGIN = ("hms", "hms_local_dev")
BILLING_QUEUE = "billing.admissions"
DEAD_QUEUE = f"{BILLING_QUEUE}.dead"
MOST_LETTERS = 1000  # the most the management API returns at once
# Removed by one test; no other test admits to a ward of this type.
TARIFF = "BED_DAY_PEDIATRIC"
LIMIT_SECONDS = 3.0
RECOVERY_SECONDS = 90.0
# Once Patients is healthy again, how long its callers may go on answering 503.
CALLERS_RECOVERY_SECONDS = 15.0
GENERAL_DAY_CASE = 25_000 + 40_000  # the admission fee and one general bed day, in pence


@pytest.fixture(autouse=True)
def only_the_services(stack):
    if stack.version != "ms":
        pytest.skip("only the services have these states")


def billing_sql(statement: str) -> str:
    return support.compose(
        *("exec", "-T", "db", "psql", "-U", "hms", "-d", "hms_billing"),
        *("-v", "ON_ERROR_STOP=1", "-q", "-At", "-c", statement),
    ).strip()


def queue_state(name: str) -> tuple[int, int]:
    """(messages ready, consumers), as the broker knows them now."""
    connection = pika.BlockingConnection(pika.URLParameters(BROKER_URL))
    try:
        state = connection.channel().queue_declare(name, passive=True).method
        return state.message_count, state.consumer_count
    finally:
        connection.close()


def dead_letters() -> list[dict]:
    """The events in the billing dead-letter queue, read and put back, oldest first."""
    response = httpx.post(
        f"{MANAGEMENT_API}/queues/{quote('/', safe='')}/{DEAD_QUEUE}/get",
        json={"count": MOST_LETTERS, "ackmode": "ack_requeue_true", "encoding": "auto"},
        auth=BROKER_LOGIN,
        timeout=30,
        trust_env=False,
    )
    response.raise_for_status()
    letters = [json.loads(message["payload"]) for message in response.json()]
    assert len(letters) < MOST_LETTERS, f"empty {DEAD_QUEUE}: too full to count"
    return letters


def remove_dead_letters(admission_id: str) -> None:
    """Take this admission's events off the dead-letter queue and leave every other one."""
    connection = pika.BlockingConnection(pika.URLParameters(BROKER_URL))
    try:
        channel = connection.channel()
        others = []
        while (message := channel.basic_get(DEAD_QUEUE))[0] is not None:
            method, _properties, body = message
            if json.loads(body)["payload"].get("admission_id") == admission_id:
                channel.basic_ack(method.delivery_tag)
            else:
                others.append(method.delivery_tag)
        for delivery_tag in others:
            channel.basic_nack(delivery_tag, requeue=True)
    finally:
        connection.close()


def events_of(admission_id: str) -> list[str]:
    return [
        event["name"]
        for event in dead_letters()
        if event["payload"].get("admission_id") == admission_id
    ]


def admission(patient: dict, bed_id: str) -> dict:
    return {"patient_id": patient["id"], "bed_id": bed_id, "reason": "Synthetic"}


def test_ward_without_tariff_admits_and_dead_letters(hospital, make_ward):
    """Spec §7.5: billing's trouble no longer blocks the ward, as it does in the monolith."""
    patient = hospital.patient()
    ward = make_ward("pediatric")
    row = billing_sql(f"SELECT row_to_json(t) FROM tariffs t WHERE code = '{TARIFF}'")
    assert row, f"the tariff {TARIFF} is already missing: reset the stack"
    depth = len(dead_letters())
    stay = None
    try:
        billing_sql(f"DELETE FROM tariffs WHERE code = '{TARIFF}'")

        stay = created(hospital.doctor.post("/admissions", json=admission(patient, ward.beds[0])))

        eventually(lambda: events_of(stay["id"]) == ["PatientAdmitted"], timeout=30)
        assert len(dead_letters()) == depth + 1
        assert hospital.accounts(patient["id"]) == []
    finally:
        literal = row.replace("'", "''")
        billing_sql(
            "INSERT INTO tariffs SELECT * FROM "
            f"json_populate_record(NULL::tariffs, '{literal}') ON CONFLICT (code) DO NOTHING"
        )
        assert billing_sql(f"SELECT row_to_json(t) FROM tariffs t WHERE code = '{TARIFF}'") == row
        if stay is not None:
            # With no account, the cancellation that frees the bed is dead-lettered too.
            ward.free_the_beds()
            try:
                eventually(
                    lambda: events_of(stay["id"]) == ["PatientAdmitted", "AdmissionCancelled"],
                    timeout=30,
                )
            finally:
                remove_dead_letters(stay["id"])
    assert len(dead_letters()) == depth


def post_once_recovered(client: httpx.Client, path: str, body: dict) -> dict:
    """Post until the answer is not 503, then expect 201. A 503 has saved nothing, and the
    service refuses a second admission of the patient or a second booking of the same time,
    so trying again cannot make two."""

    def answered() -> httpx.Response | None:
        response = client.post(path, json=body)
        return None if response.status_code == 503 else response

    return created(eventually(answered, timeout=CALLERS_RECOVERY_SECONDS, interval=1))


def test_patients_down_gives_503(hospital, make_ward):
    patient, practitioner = hospital.patient(), hospital.practitioner()
    ward = make_ward()
    # So that the services have their signing keys and pooled connections already.
    ok(hospital.nurse.get(f"/wards/{ward.id}/beds"))
    day = booking(patient["id"], practitioner["id"])["start_at"][:10]

    def patients_healthy() -> None:
        def answers() -> bool:
            return hospital.nurse.get("/health/patients").status_code == 200

        eventually(answers, timeout=RECOVERY_SECONDS, interval=1)

    admit = admission(patient, ward.beds[0])
    book = booking(patient["id"], practitioner["id"])

    with support.stopped("patients", patients_healthy):
        for client, path, body in (
            (hospital.doctor, "/admissions", admit),
            (hospital.receptionist, "/appointments", book),
        ):
            started = time.monotonic()
            response = client.post(path, json=body)
            elapsed = time.monotonic() - started

            assert response.status_code == 503, f"{path}: {response.status_code} {response.text}"
            assert response.headers["Retry-After"] == "1"
            assert elapsed < LIMIT_SECONDS, f"{path} answered after {elapsed:.2f} s"

        assert ok(hospital.doctor.get("/admissions", params={"patient_id": patient["id"]})) == []
        booked = hospital.doctor.get(
            "/appointments", params={"practitioner_id": practitioner["id"], "day": day}
        )
        assert ok(booked) == []
        beds = ok(hospital.nurse.get(f"/wards/{ward.id}/beds"))
        assert {bed["status"] for bed in beds} == {"available"}

    # Admissions and Scheduling, which saw Patients fail, must be able to reach it again.
    # The booking comes first: a patient in hospital cannot be booked.
    appointment = post_once_recovered(hospital.receptionist, "/appointments", book)
    stay = post_once_recovered(hospital.doctor, "/admissions", admit)
    reason = {"reason": "End-to-end clean-up"}
    ok(hospital.receptionist.post(f"/appointments/{appointment['id']}/cancel", json=reason))
    ok(hospital.doctor.post(f"/admissions/{stay['id']}/cancel", json=reason))

    assert ok(hospital.nurse.get(f"/patients/{patient['id']}"))["id"] == patient["id"]
    hospital.assert_audited(
        patient["id"],
        ("PatientRegistered", "reception.rita"),
        ("PatientRecordViewed", "nurse.joy"),
        ("PatientAdmitted", "dr.ali"),
        ("AdmissionCancelled", "dr.ali"),
        ("BillingAccountVoided", "dr.ali"),
        ("AppointmentBooked", "reception.rita"),
        ("AppointmentCancelled", "reception.rita"),
    )


def test_billing_down_admissions_continue_and_invoices_catch_up(hospital, make_ward):
    patient = hospital.patient()
    ward = make_ward("general")

    def worker_consuming() -> None:
        eventually(lambda: queue_state(BILLING_QUEUE)[1] == 1, timeout=RECOVERY_SECONDS, interval=1)
        assert "billing-worker" in support.running_services()

    with support.stopped("billing-worker", worker_consuming):
        eventually(lambda: queue_state(BILLING_QUEUE)[1] == 0, timeout=30)
        waiting = queue_state(BILLING_QUEUE)[0]

        stay = created(hospital.doctor.post("/admissions", json=admission(patient, ward.beds[0])))
        ok(
            hospital.doctor.post(
                f"/admissions/{stay['id']}/discharge", json={"disposition": "home"}
            )
        )

        # Both events are waiting for the worker, and nothing has been billed.
        eventually(lambda: queue_state(BILLING_QUEUE)[0] == waiting + 2)
        assert hospital.accounts(patient["id"]) == []

    def invoiced() -> list[dict]:
        accounts = hospital.accounts(patient["id"])
        assert [a["status"] for a in accounts] == ["invoiced"], f"accounts are {accounts}"
        return accounts

    eventually(invoiced, timeout=30)
    hospital.assert_audited(
        patient["id"],
        ("PatientRegistered", "reception.rita"),
        ("PatientAdmitted", "dr.ali"),
        ("PatientDischarged", "dr.ali"),
        ("InvoiceIssued", "dr.ali"),
    )
    (account,) = invoiced()  # after the settling above: still exactly one
    assert account["total_minor"] == GENERAL_DAY_CASE
