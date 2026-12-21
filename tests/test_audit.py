import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError

from hms.modules.audit.models import AuditEntry
from hms.shared.events import DomainEvent
from tests.conftest import (
    DEFAULT_HEADERS,
    add_practitioner,
    auth_headers,
    drain_outbox_into_audit,
    is_postgres,
    only_in_sync_audit_mode,
    register_patient,
    tomorrow_at,
)


def test_registration_and_views_are_audited_with_actor(client):
    patient = register_patient(client)
    client.get(f"/patients/{patient['id']}")
    client.get(f"/patients/{patient['id']}/fhir", headers=auth_headers("nurse.joy", "nurse"))

    drain_outbox_into_audit(client.app)
    entries = client.get("/audit", params={"subject_id": patient["id"]}).json()

    # Newest first.
    assert [(e["event_name"], e["actor"]) for e in entries] == [
        ("PatientRecordViewed", "nurse.joy"),
        ("PatientRecordViewed", "dr.test"),
        ("PatientRegistered", "dr.test"),
    ]
    assert entries[0]["payload"] == {"patient_id": patient["id"], "view": "fhir"}


def test_appointment_events_land_in_the_patient_trail(client):
    patient = register_patient(client)
    doctor = add_practitioner(client)
    appointment = client.post(
        "/appointments",
        json={
            "patient_id": patient["id"],
            "practitioner_id": doctor["id"],
            "start_at": tomorrow_at(9).isoformat(),
        },
    ).json()
    client.post(f"/appointments/{appointment['id']}/cancel", json={"reason": "Clinic closed"})

    drain_outbox_into_audit(client.app)
    names = [
        e["event_name"] for e in client.get("/audit", params={"subject_id": patient["id"]}).json()
    ]

    assert names == ["AppointmentCancelled", "AppointmentBooked", "PatientRegistered"]


def test_chain_verifies_when_untouched(client):
    patient = register_patient(client)
    client.get(f"/patients/{patient['id']}")

    drain_outbox_into_audit(client.app)
    result = client.get("/audit/verify").json()

    assert result == {"valid": True, "entries_checked": 2, "first_invalid_entry_id": None}


def test_tampering_is_detected(client):
    patient = register_patient(client)
    client.get(f"/patients/{patient['id']}")
    client.get(f"/patients/{patient['id']}")
    drain_outbox_into_audit(client.app)  # there must be entries to tamper with

    rewrite_actor = update(AuditEntry).where(AuditEntry.id == 2).values(actor="someone.else")
    with client.app.state.db.session_factory() as session:
        if is_postgres(client):
            # Layer 1: the database refuses to change audit history.
            with pytest.raises(DBAPIError, match="append-only"):
                session.execute(rewrite_actor)
            session.rollback()
            # A privileged attacker switches the trigger off first...
            session.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_append_only"))
        # ...and quietly rewrites who viewed the record.
        session.execute(rewrite_actor)
        if is_postgres(client):
            session.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_append_only"))
        session.commit()

    # Layer 2: the hash chain still exposes the edit.

    result = client.get("/audit/verify").json()

    assert result["valid"] is False
    assert result["first_invalid_entry_id"] == 2
    assert result["entries_checked"] == 1


def test_failed_request_leaves_no_audit_entry(client):
    client.post(
        "/appointments",
        json={
            "patient_id": "missing",
            "practitioner_id": "x",
            "start_at": tomorrow_at(9).isoformat(),
        },
    )

    drain_outbox_into_audit(client.app)
    assert client.get("/audit").json() == []


def _post_without_raising(client, url, body):
    """Return the status the real HTTP client would receive, instead of re-raising."""
    raw = TestClient(client.app, raise_server_exceptions=False, headers=DEFAULT_HEADERS)
    return raw.post(url, json=body)


def test_handler_failure_rolls_back_the_business_change(client):
    def broken_handler(event: DomainEvent, session) -> None:
        raise RuntimeError("audit storage unavailable")

    client.app.state.bus.subscribe_all(broken_handler)
    response = _post_without_raising(
        client,
        "/patients",
        {
            "given_name": "Zara",
            "family_name": "Ali",
            "birth_date": "1985-01-01",
            "gender": "female",
        },
    )
    client.app.state.bus._catch_all.remove(broken_handler)

    assert response.status_code == 500
    assert client.get("/patients", params={"q": "zara"}).json() == []


def test_commit_failure_is_reported_to_the_client(client):
    """The client must never see 201 for a change that wasn't saved."""

    def fail_on_commit(event: DomainEvent, session) -> None:
        def explode(_session) -> None:
            raise RuntimeError("database went away during commit")

        sqlalchemy_event.listen(session, "before_commit", explode, once=True)

    client.app.state.bus.subscribe_all(fail_on_commit)
    response = _post_without_raising(
        client,
        "/patients",
        {
            "given_name": "Omar",
            "family_name": "Farooq",
            "birth_date": "1970-03-03",
            "gender": "male",
        },
    )
    client.app.state.bus._catch_all.remove(fail_on_commit)

    assert response.status_code == 500
    assert client.get("/patients", params={"q": "omar"}).json() == []


@only_in_sync_audit_mode
def test_redelivered_event_is_recorded_once(client):
    event = DomainEvent(actor="broker.test")
    for _ in range(2):
        with client.app.state.db.session_factory.begin() as session:
            client.app.state.bus.publish(event, session)

    drain_outbox_into_audit(client.app)
    assert client.get("/audit/verify").json()["entries_checked"] == 1
