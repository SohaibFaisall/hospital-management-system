from datetime import UTC, datetime, timedelta

import pytest

from hms.modules.admissions.events import (
    AdmissionCancelled,
    BedStatusChanged,
    PatientAdmitted,
    PatientDischarged,
    PatientTransferred,
)
from hms.modules.billing.events import (
    BillingAccountVoided,
    InvoiceIssued,
    InvoicePaid,
    PaymentRecorded,
    TariffChanged,
)
from hms.modules.patients.events import PatientRecordViewed, PatientRegistered
from hms.modules.scheduling.events import AppointmentBooked, AppointmentCancelled
from hms.shared import event_codec
from hms.shared.event_codec import UnknownEventError
from hms.shared.events import DomainEvent, EventBus

START = datetime(2026, 3, 4, 9, 30, tzinfo=UTC)

ALL_EVENTS = [
    PatientRegistered(patient_id="p1", mrn="MRN-1", actor="dr.test"),
    PatientRecordViewed(patient_id="p1", view="fhir", actor="nurse.joy"),
    AppointmentBooked(
        appointment_id="a1",
        patient_id="p1",
        practitioner_id="d1",
        start_at=START,
        end_at=START + timedelta(minutes=30),
    ),
    AppointmentCancelled(appointment_id="a1", patient_id="p1", reason="patient request"),
    PatientAdmitted(
        admission_id="m1",
        patient_id="p1",
        ward_id="w1",
        ward_type="icu",
        bed_id="b1",
        attending_practitioner_id=None,
    ),
    PatientAdmitted(
        admission_id="m2",
        patient_id="p1",
        ward_id="w1",
        ward_type="general",
        bed_id="b2",
        attending_practitioner_id="d1",
    ),
    PatientTransferred(
        admission_id="m1",
        patient_id="p1",
        from_bed_id="b1",
        to_bed_id="b2",
        to_ward_type="general",
        reason="stable",
    ),
    PatientDischarged(admission_id="m1", patient_id="p1", bed_id="b2", disposition="home"),
    AdmissionCancelled(admission_id="m1", patient_id="p1", bed_id="b1", reason="entered in error"),
    BedStatusChanged(bed_id="b1", from_status="occupied", to_status="cleaning", reason=None),
    InvoiceIssued(
        account_id="c1",
        admission_id="m1",
        patient_id="p1",
        total_minor=123456,
        currency="USD",
    ),
    PaymentRecorded(
        account_id="c1", patient_id="p1", amount_minor=5000, method="card", balance_minor=0
    ),
    InvoicePaid(account_id="c1", patient_id="p1", total_minor=5000),
    BillingAccountVoided(account_id="c1", admission_id="m1", patient_id="p1", reason="cancelled"),
    TariffChanged(code="BED-ICU", old_price_minor=100, new_price_minor=150),
]


def _event_classes() -> set[type[DomainEvent]]:
    return {type(event) for event in ALL_EVENTS}


@pytest.mark.parametrize("event", ALL_EVENTS, ids=lambda e: e.name)
def test_every_event_round_trips(event):
    assert event_codec.decode(event_codec.encode(event)) == event


def test_every_defined_event_class_is_covered_and_registered():
    defined: set[type[DomainEvent]] = set()
    stack = list(DomainEvent.__subclasses__())
    while stack:
        cls = stack.pop()
        defined.add(cls)
        stack.extend(cls.__subclasses__())
    app_events = {c for c in defined if c.__module__.startswith("hms.modules.")}
    assert app_events == _event_classes()


def test_encode_uses_the_documented_envelope_with_utc_iso_datetimes():
    import json

    local = datetime(2026, 3, 4, 11, 30, tzinfo=UTC).astimezone(UTC)
    event = AppointmentBooked(
        appointment_id="a1",
        patient_id="p1",
        practitioner_id="d1",
        start_at=local,
        end_at=local + timedelta(hours=1),
        occurred_at=local,
        actor="dr.test",
        event_id="e-1",
    )
    body = json.loads(event_codec.encode(event))
    assert body["name"] == "AppointmentBooked"
    assert body["event_id"] == "e-1"
    assert body["actor"] == "dr.test"
    assert body["occurred_at"] == "2026-03-04T11:30:00+00:00"
    assert body["payload"]["start_at"] == "2026-03-04T11:30:00+00:00"
    assert set(body) == {"event_id", "occurred_at", "actor", "name", "payload"}


def test_naive_datetimes_round_trip_exactly():
    event = AppointmentBooked(
        appointment_id="a1",
        patient_id="p1",
        practitioner_id="d1",
        start_at=datetime(2026, 3, 4, 9, 30),
        end_at=datetime(2026, 3, 4, 10, 0),
    )
    decoded = event_codec.decode(event_codec.encode(event))
    assert decoded == event
    assert decoded.start_at.tzinfo is None


def test_unknown_event_name_raises():
    body = (
        b'{"event_id":"x","occurred_at":"2026-03-04T09:30:00+00:00",'
        b'"actor":"a","name":"Nope","payload":{}}'
    )
    with pytest.raises(UnknownEventError):
        event_codec.decode(body)


def test_routing_key_is_service_dot_event_name():
    event = PatientRegistered(patient_id="p1", mrn="MRN-1")
    assert event_codec.routing_key("patients", event) == "patients.PatientRegistered"


def test_deliver_skips_catch_all_handlers():
    bus = EventBus()
    seen: list[str] = []
    bus.subscribe_all(lambda event, session: seen.append("catch-all"))
    bus.subscribe(PatientRegistered, lambda event, session: seen.append("specific"))
    event = PatientRegistered(patient_id="p1", mrn="MRN-1")

    bus.deliver(event, session=None)  # type: ignore[arg-type]
    assert seen == ["specific"]

    seen.clear()
    bus.publish(event, session=None)  # type: ignore[arg-type]
    assert seen == ["catch-all", "specific"]


def test_an_admission_stored_before_the_emergency_field_still_decodes():
    import json

    event = PatientAdmitted(
        admission_id="m1",
        patient_id="p1",
        ward_id="w1",
        ward_type="icu",
        bed_id="b1",
        attending_practitioner_id=None,
        emergency=True,
    )
    body = json.loads(event_codec.encode(event))
    assert body["payload"].pop("emergency") is True

    decoded = event_codec.decode(json.dumps(body).encode())

    assert decoded.emergency is False
