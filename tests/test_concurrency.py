"""Race-condition tests. They need real concurrent transactions, so PostgreSQL only.

Each test releases many requests at the same instant (a thread barrier) and checks
that the database invariants still hold.
"""

import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import (
    ALL_ROLES,
    TEST_DATABASE_URL,
    add_practitioner,
    auth_headers,
    drain_outbox_into_audit,
    register_patient,
    tomorrow_at,
)

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="needs PostgreSQL (set HMS_TEST_DATABASE_URL)"
)

PARALLEL_REQUESTS = 10


def fire_simultaneously(client: TestClient, bodies: list[tuple[str, dict[str, Any]]]) -> list[int]:
    """POST every (url, body) at the same moment, each from its own thread and client."""
    barrier = threading.Barrier(len(bodies))

    def send(url: str, body: dict[str, Any]) -> int:
        own_client = TestClient(client.app, headers=auth_headers("load.test", *ALL_ROLES))
        barrier.wait()
        return own_client.post(url, json=body).status_code

    with ThreadPoolExecutor(max_workers=len(bodies)) as pool:
        return list(pool.map(lambda args: send(*args), bodies))


def test_same_slot_booked_concurrently_has_exactly_one_winner(client):
    doctor = add_practitioner(client)
    patients = [
        register_patient(client, given_name=f"Patient{i}", birth_date=f"1980-01-{i + 1:02d}")
        for i in range(PARALLEL_REQUESTS)
    ]
    slot = tomorrow_at(9).isoformat()

    statuses = fire_simultaneously(
        client,
        [
            (
                "/appointments",
                {"patient_id": p["id"], "practitioner_id": doctor["id"], "start_at": slot},
            )
            for p in patients
        ],
    )

    assert Counter(statuses) == {201: 1, 409: PARALLEL_REQUESTS - 1}


def test_audit_chain_stays_intact_under_concurrent_writes(client):
    statuses = fire_simultaneously(
        client,
        [
            (
                "/patients",
                {
                    "given_name": f"Concurrent{i}",
                    "family_name": "Writer",
                    "birth_date": "1975-06-15",
                    "gender": "other",
                },
            )
            for i in range(PARALLEL_REQUESTS)
        ],
    )

    assert statuses == [201] * PARALLEL_REQUESTS
    drain_outbox_into_audit(client.app)
    assert client.get("/audit/verify").json() == {
        "valid": True,
        "entries_checked": PARALLEL_REQUESTS,
        "first_invalid_entry_id": None,
    }


def _ward_with_beds(client: TestClient, count: int) -> list[str]:
    ward = client.post(
        "/wards", json={"code": "RACE", "name": "Race", "ward_type": "general"}
    ).json()
    return [
        client.post(f"/wards/{ward['id']}/beds", json={"label": f"B{i}"}).json()["id"]
        for i in range(count)
    ]


def test_same_bed_admitted_concurrently_has_exactly_one_winner(client):
    (bed_id,) = _ward_with_beds(client, 1)
    patients = [
        register_patient(client, given_name=f"Inpatient{i}", birth_date=f"1970-03-{i + 1:02d}")
        for i in range(PARALLEL_REQUESTS)
    ]

    statuses = fire_simultaneously(
        client,
        [
            ("/admissions", {"patient_id": p["id"], "bed_id": bed_id, "reason": "Race"})
            for p in patients
        ],
    )

    assert Counter(statuses) == {201: 1, 409: PARALLEL_REQUESTS - 1}


def test_same_patient_admitted_concurrently_to_different_beds_once(client):
    beds = _ward_with_beds(client, PARALLEL_REQUESTS)
    patient = register_patient(client)

    statuses = fire_simultaneously(
        client,
        [
            ("/admissions", {"patient_id": patient["id"], "bed_id": bed_id, "reason": "Race"})
            for bed_id in beds
        ],
    )

    assert Counter(statuses) == {201: 1, 409: PARALLEL_REQUESTS - 1}
    occupied = client.get("/admissions", params={"status": "admitted"}).json()
    assert len(occupied) == 1


def test_crossing_transfers_do_not_deadlock(client):
    """Patient A (bed 1) -> bed 2 while patient B (bed 2) -> bed 1, many times at once.

    Each transfer locks both beds. Locked in request order, the two would wait on each
    other forever (PostgreSQL kills one: a 500). Locked in ID order, one simply waits.
    Both targets are occupied, so every request must end in a clean 409.
    """
    first, second = _ward_with_beds(client, 2)
    a = client.post(
        "/admissions",
        json={"patient_id": register_patient(client)["id"], "bed_id": first, "reason": "x"},
    ).json()
    b = client.post(
        "/admissions",
        json={
            "patient_id": register_patient(client, given_name="Zara")["id"],
            "bed_id": second,
            "reason": "x",
        },
    ).json()

    requests = [
        (f"/admissions/{a['id']}/transfer", {"to_bed_id": second, "reason": "swap"}),
        (f"/admissions/{b['id']}/transfer", {"to_bed_id": first, "reason": "swap"}),
    ] * (PARALLEL_REQUESTS // 2)
    statuses = fire_simultaneously(client, requests)

    assert statuses == [409] * len(requests)


def test_concurrent_payments_never_overpay_an_invoice(client):
    """Ten cashiers each try to settle the full balance at once: exactly one succeeds."""
    (bed_id,) = _ward_with_beds(client, 1)
    patient = register_patient(client)
    admission = client.post(
        "/admissions", json={"patient_id": patient["id"], "bed_id": bed_id, "reason": "x"}
    ).json()
    client.post(f"/admissions/{admission['id']}/discharge", json={"disposition": "home"})
    (account,) = client.get("/billing/accounts", params={"patient_id": patient["id"]}).json()

    statuses = fire_simultaneously(
        client,
        [
            (
                f"/billing/accounts/{account['id']}/payments",
                {"amount_minor": account["balance_minor"], "method": "card"},
            )
        ]
        * PARALLEL_REQUESTS,
    )

    assert Counter(statuses) == {201: 1, 422: PARALLEL_REQUESTS - 1}
    settled = client.get(f"/billing/accounts/{account['id']}").json()
    assert (settled["status"], settled["paid_minor"]) == ("paid", account["total_minor"])
