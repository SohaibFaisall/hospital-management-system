"""The billing saga, end to end through the API and as an event consumer."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete, update

from hms.modules.admissions.events import (
    AdmissionCancelled,
    PatientAdmitted,
    PatientDischarged,
    PatientTransferred,
)
from hms.modules.admissions.models import Admission
from hms.modules.billing.models import Tariff
from tests.conftest import drain_outbox_into_audit, only_in_sync_audit_mode, register_patient

ADMISSION_FEE, GENERAL_DAY, ICU_DAY = 25_000, 40_000, 180_000


# --- Helpers -------------------------------------------------------------------


def make_ward(client: TestClient, ward_type: str = "general", code: str = "GEN") -> str:
    ward = client.post("/wards", json={"code": code, "name": code, "ward_type": ward_type}).json()
    return client.post(f"/wards/{ward['id']}/beds", json={"label": "B1"}).json()["id"]


def admit(client: TestClient, bed_id: str, **patient: Any) -> dict:
    patient_id = register_patient(client, **patient)["id"]
    response = client.post(
        "/admissions", json={"patient_id": patient_id, "bed_id": bed_id, "reason": "Observation"}
    )
    assert response.status_code == 201, response.text
    return response.json()


def account_for(client: TestClient, admission: dict) -> dict:
    accounts = client.get("/billing/accounts", params={"patient_id": admission["patient_id"]})
    (summary,) = accounts.json()
    return client.get(f"/billing/accounts/{summary['id']}").json()


def deliver(client: TestClient, *events: Any) -> None:
    """Publish events as Admissions would, each in its own transaction."""
    for event in events:
        with client.app.state.db.session_factory.begin() as session:
            client.app.state.bus.publish(event, session)


def at(day: int, hour: int) -> datetime:
    return datetime(2026, 1, day, hour, tzinfo=UTC)


# --- Saga through the API ------------------------------------------------------


def test_admission_opens_an_account_with_the_admission_fee(client):
    admission = admit(client, make_ward(client))

    account = account_for(client, admission)

    assert account["status"] == "open"
    assert account["admission_id"] == admission["id"]
    assert account["currency"] == "GBP"
    assert [(line["code"], line["amount_minor"]) for line in account["lines"]] == [
        ("ADMISSION", ADMISSION_FEE)
    ]


def test_discharge_issues_the_invoice(client):
    admission = admit(client, make_ward(client))

    client.post(f"/admissions/{admission['id']}/discharge", json={"disposition": "home"})
    account = account_for(client, admission)

    assert account["status"] == "invoiced"
    assert [(line["code"], line["quantity"]) for line in account["lines"]] == [
        ("ADMISSION", 1),
        ("BED_DAY_GENERAL", 1),  # a day case: no midnight crossed
    ]
    assert account["total_minor"] == account["balance_minor"] == ADMISSION_FEE + GENERAL_DAY
    drain_outbox_into_audit(client.app)
    trail = client.get("/audit", params={"subject_id": admission["patient_id"]}).json()
    assert trail[0]["event_name"] == "InvoiceIssued"
    assert trail[0]["payload"]["total_minor"] == ADMISSION_FEE + GENERAL_DAY


def test_payments_settle_the_invoice(client):
    admission = admit(client, make_ward(client))
    client.post(f"/admissions/{admission['id']}/discharge", json={"disposition": "home"})
    account_id = account_for(client, admission)["id"]
    url = f"/billing/accounts/{account_id}/payments"

    first = client.post(url, json={"amount_minor": 15_000, "method": "card"})
    too_much = client.post(url, json={"amount_minor": 50_001, "method": "cash"})
    rest = client.post(url, json={"amount_minor": 50_000, "method": "insurance", "reference": "C1"})
    after_paid = client.post(url, json={"amount_minor": 1, "method": "cash"})

    assert first.status_code == 201 and first.json()["balance_minor"] == 50_000
    assert too_much.status_code == 422
    assert rest.status_code == 201 and rest.json()["status"] == "paid"
    assert [p["received_by"] for p in rest.json()["payments"]] == ["dr.test", "dr.test"]
    assert after_paid.status_code == 422
    drain_outbox_into_audit(client.app)
    trail = client.get("/audit", params={"subject_id": admission["patient_id"]}).json()
    assert [e["event_name"] for e in trail[:3]] == [
        "InvoicePaid",
        "PaymentRecorded",
        "PaymentRecorded",
    ]


def test_no_payment_before_the_invoice_is_issued(client):
    admission = admit(client, make_ward(client))
    account_id = account_for(client, admission)["id"]

    response = client.post(
        f"/billing/accounts/{account_id}/payments", json={"amount_minor": 100, "method": "cash"}
    )

    assert response.status_code == 422


# --- Compensation --------------------------------------------------------------


def test_cancelling_an_admission_voids_its_account(client):
    bed_id = make_ward(client)
    admission = admit(client, bed_id)

    response = client.post(
        f"/admissions/{admission['id']}/cancel", json={"reason": "Wrong patient selected"}
    )
    account = account_for(client, admission)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"
    assert account["status"] == "void"
    assert account["total_minor"] == 0
    assert account["void_reason"] == "Wrong patient selected"
    drain_outbox_into_audit(client.app)
    trail = client.get("/audit", params={"subject_id": admission["patient_id"]}).json()
    assert [e["event_name"] for e in trail[:2]] == ["BillingAccountVoided", "AdmissionCancelled"]
    # The patient may be admitted again once the bed is cleaned.
    client.post(f"/beds/{bed_id}/status", json={"status": "available"})
    again = client.post(
        "/admissions",
        json={"patient_id": admission["patient_id"], "bed_id": bed_id, "reason": "Correct one"},
    )
    assert again.status_code == 201


def test_old_admissions_must_be_discharged_not_cancelled(client):
    admission = admit(client, make_ward(client))
    with client.app.state.db.session_factory.begin() as session:
        session.execute(
            update(Admission)
            .where(Admission.id == admission["id"])
            .values(admitted_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=25))
        )

    response = client.post(f"/admissions/{admission['id']}/cancel", json={"reason": "Too late"})

    assert response.status_code == 422
    assert account_for(client, admission)["status"] == "open"


# --- Tariffs -------------------------------------------------------------------


def test_tariff_changes_never_alter_charges_already_made(client):
    admission = admit(client, make_ward(client))

    change = client.put("/billing/tariffs/ADMISSION", json={"unit_price_minor": 99_999})
    client.post(f"/admissions/{admission['id']}/discharge", json={"disposition": "home"})

    assert change.status_code == 200
    lines = {
        line["code"]: line["unit_price_minor"] for line in account_for(client, admission)["lines"]
    }
    assert lines["ADMISSION"] == ADMISSION_FEE


def test_missing_tariff_blocks_the_admission_in_the_monolith(client):
    """The cost of one shared transaction: a billing gap stops a clinical action.

    Phase 2 measures the opposite trade-off (admission succeeds, billing lags).
    """
    bed_id = make_ward(client, ward_type="icu", code="ICU")
    with client.app.state.db.session_factory.begin() as session:
        session.execute(delete(Tariff).where(Tariff.code == "BED_DAY_ICU"))
    patient_id = register_patient(client)["id"]

    response = client.post(
        "/admissions", json={"patient_id": patient_id, "bed_id": bed_id, "reason": "Sepsis"}
    )

    assert response.status_code == 422
    assert "BED_DAY_ICU" in response.json()["detail"]
    assert client.get("/admissions", params={"patient_id": patient_id}).json() == []
    beds = client.get("/wards").json()[0]["census"]
    assert beds["available"] == 1  # the bed was never taken


# --- Billing as an event consumer (no Admissions tables involved) -------------


def test_multi_day_stay_with_transfer_is_billed_by_midnight_census(client):
    patient_id = register_patient(client)["id"]
    deliver(
        client,
        PatientAdmitted(
            occurred_at=at(10, 10),
            admission_id="adm-1",
            patient_id=patient_id,
            ward_id="w",
            ward_type="general",
            bed_id="b1",
            attending_practitioner_id=None,
        ),
        PatientTransferred(
            occurred_at=at(11, 15),
            admission_id="adm-1",
            patient_id=patient_id,
            from_bed_id="b1",
            to_bed_id="b2",
            to_ward_type="icu",
            reason="Deteriorating",
        ),
        PatientDischarged(
            occurred_at=at(14, 9),
            admission_id="adm-1",
            patient_id=patient_id,
            bed_id="b2",
            disposition="home",
        ),
    )

    account = account_for(client, {"patient_id": patient_id})

    # Midnights: 11th in general; 12th, 13th, 14th in ICU.
    assert [(line["code"], line["quantity"]) for line in account["lines"]] == [
        ("ADMISSION", 1),
        ("BED_DAY_GENERAL", 1),
        ("BED_DAY_ICU", 3),
    ]
    assert account["total_minor"] == ADMISSION_FEE + GENERAL_DAY + 3 * ICU_DAY


@only_in_sync_audit_mode
def test_redelivered_events_are_processed_once(client):
    """A message broker may deliver twice (Phase 2). Billing must not double-charge."""
    patient_id = register_patient(client)["id"]
    admitted = PatientAdmitted(
        occurred_at=at(10, 10),
        admission_id="adm-2",
        patient_id=patient_id,
        ward_id="w",
        ward_type="general",
        bed_id="b1",
        attending_practitioner_id=None,
    )
    discharged = PatientDischarged(
        occurred_at=at(12, 9),
        admission_id="adm-2",
        patient_id=patient_id,
        bed_id="b1",
        disposition="home",
    )

    deliver(client, admitted, admitted, discharged, discharged)
    account = account_for(client, {"patient_id": patient_id})

    assert [(line["code"], line["quantity"]) for line in account["lines"]] == [
        ("ADMISSION", 1),
        ("BED_DAY_GENERAL", 2),
    ]


def test_cancellation_after_transfers_still_voids(client):
    patient_id = register_patient(client)["id"]
    deliver(
        client,
        PatientAdmitted(
            occurred_at=at(10, 10),
            admission_id="adm-3",
            patient_id=patient_id,
            ward_id="w",
            ward_type="general",
            bed_id="b1",
            attending_practitioner_id=None,
        ),
        PatientTransferred(
            occurred_at=at(10, 12),
            admission_id="adm-3",
            patient_id=patient_id,
            from_bed_id="b1",
            to_bed_id="b2",
            to_ward_type="surgical",
            reason="x",
        ),
        AdmissionCancelled(
            occurred_at=at(10, 13),
            admission_id="adm-3",
            patient_id=patient_id,
            bed_id="b2",
            reason="Duplicate admission",
        ),
    )

    account = account_for(client, {"patient_id": patient_id})

    assert (account["status"], account["total_minor"]) == ("void", 0)


# --- Emergency admissions ------------------------------------------------------


def emergency(patient_id: str) -> PatientAdmitted:
    return PatientAdmitted(
        occurred_at=at(10, 10),
        admission_id="adm-4",
        patient_id=patient_id,
        ward_id="w",
        ward_type="general",
        bed_id="b1",
        attending_practitioner_id=None,
        emergency=True,
    )


def test_an_emergency_admission_is_charged_a_second_fee(client):
    patient_id = register_patient(client)["id"]
    deliver(client, emergency(patient_id))

    account = account_for(client, {"patient_id": patient_id})

    assert [(line["code"], line["amount_minor"]) for line in account["lines"]] == [
        ("ADMISSION", ADMISSION_FEE),
        ("EMERGENCY", 15_000),
    ]


@only_in_sync_audit_mode
def test_an_emergency_admission_delivered_twice_is_charged_once(client):
    patient_id = register_patient(client)["id"]
    admitted = emergency(patient_id)
    deliver(client, admitted, admitted)

    account = account_for(client, {"patient_id": patient_id})

    assert account["total_minor"] == ADMISSION_FEE + 15_000


def test_a_cancelled_emergency_admission_owes_nothing(client):
    patient_id = register_patient(client)["id"]
    deliver(
        client,
        emergency(patient_id),
        AdmissionCancelled(
            occurred_at=at(10, 11),
            admission_id="adm-4",
            patient_id=patient_id,
            bed_id="b1",
            reason="Entered in error",
        ),
    )

    account = account_for(client, {"patient_id": patient_id})

    assert (account["status"], account["total_minor"]) == ("void", 0)
