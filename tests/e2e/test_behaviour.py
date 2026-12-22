"""What every version must do alike. In M-sync the audit entries and the invoice exist when
the response arrives; in M-async and the services they arrive shortly after."""

from tests.e2e.conftest import booking, created, ok

# Actors: the demo users of docker/keycloak/hms-realm.json.
REGISTERED = ("PatientRegistered", "reception.rita")
# The default price list, in pence.
ADMISSION_FEE = 25_000
BED_DAY = {"BED_DAY_GENERAL": 40_000, "BED_DAY_ICU": 180_000}


def test_a_patient_is_registered_found_and_viewed(hospital):
    patient = hospital.patient()

    found = ok(hospital.nurse.get("/patients", params={"q": patient["family_name"]}))
    viewed = ok(hospital.nurse.get(f"/patients/{patient['id']}"))

    assert [p["id"] for p in found] == [patient["id"]]
    assert viewed["mrn"] == patient["mrn"]
    hospital.assert_audited(patient["id"], REGISTERED, ("PatientRecordViewed", "nurse.joy"))
    views = [
        e["payload"]["view"] for e in hospital.audit_trail(patient["id"]) if "view" in e["payload"]
    ]
    assert views == ["summary"]


def test_a_record_is_exported_as_fhir(hospital):
    patient = hospital.patient()

    exported = ok(hospital.doctor.get(f"/patients/{patient['id']}/fhir"))

    assert exported["resourceType"] == "Patient"
    assert exported["id"] == patient["id"]
    hospital.assert_audited(patient["id"], REGISTERED, ("PatientRecordViewed", "dr.ali"))
    views = [
        e["payload"]["view"] for e in hospital.audit_trail(patient["id"]) if "view" in e["payload"]
    ]
    assert views == ["fhir"]


def test_an_appointment_is_booked_and_cancelled(hospital):
    patient, practitioner = hospital.patient(), hospital.practitioner()

    appointment = created(
        hospital.receptionist.post("/appointments", json=booking(patient["id"], practitioner["id"]))
    )
    cancelled = ok(
        hospital.receptionist.post(
            f"/appointments/{appointment['id']}/cancel", json={"reason": "Synthetic"}
        )
    )

    assert cancelled["status"] == "cancelled"
    hospital.assert_audited(
        patient["id"],
        REGISTERED,
        ("AppointmentBooked", "reception.rita"),
        ("AppointmentCancelled", "reception.rita"),
    )


def test_a_stay_is_invoiced_and_paid(hospital, make_ward):
    patient = hospital.patient()
    general, icu = make_ward("general"), make_ward("icu")

    stay = created(
        hospital.doctor.post(
            "/admissions",
            json={"patient_id": patient["id"], "bed_id": general.beds[0], "reason": "Synthetic"},
        )
    )
    ok(
        hospital.doctor.post(
            f"/admissions/{stay['id']}/transfer",
            json={"to_bed_id": icu.beds[0], "reason": "Synthetic"},
        )
    )
    ok(hospital.doctor.post(f"/admissions/{stay['id']}/discharge", json={"disposition": "home"}))

    def invoiced() -> dict:
        accounts = hospital.accounts(patient["id"])
        assert [a["status"] for a in accounts] == ["invoiced"], f"accounts are {accounts}"
        return accounts[0]

    account = hospital.check(invoiced)
    lines = ok(hospital.billing.get(f"/billing/accounts/{account['id']}"))["lines"]
    fee, bed_day = sorted(lines, key=lambda line: line["code"] != "ADMISSION")
    assert (fee["code"], fee["amount_minor"]) == ("ADMISSION", ADMISSION_FEE)
    # One day: in the ward the stay began in, unless a midnight fell after the transfer.
    assert bed_day["quantity"] == 1
    assert bed_day["amount_minor"] == BED_DAY[bed_day["code"]]
    assert account["total_minor"] == ADMISSION_FEE + bed_day["amount_minor"]

    paid = created(
        hospital.billing.post(
            f"/billing/accounts/{account['id']}/payments",
            json={"amount_minor": account["total_minor"], "method": "card"},
        )
    )

    assert (paid["status"], paid["balance_minor"]) == ("paid", 0)
    hospital.assert_audited(
        patient["id"],
        REGISTERED,
        ("PatientAdmitted", "dr.ali"),
        ("PatientTransferred", "dr.ali"),
        ("PatientDischarged", "dr.ali"),
        ("InvoiceIssued", "dr.ali"),
        ("PaymentRecorded", "billing.bea"),
        ("InvoicePaid", "billing.bea"),
    )
