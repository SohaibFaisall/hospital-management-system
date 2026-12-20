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

from tests.conftest import TEST_DATABASE_URL, add_practitioner, register_patient, tomorrow_at

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="needs PostgreSQL (set HMS_TEST_DATABASE_URL)"
)

PARALLEL_REQUESTS = 10


def fire_simultaneously(client: TestClient, bodies: list[tuple[str, dict[str, Any]]]) -> list[int]:
    """POST every (url, body) at the same moment, each from its own thread and client."""
    barrier = threading.Barrier(len(bodies))

    def send(url: str, body: dict[str, Any]) -> int:
        own_client = TestClient(client.app, headers={"X-Actor-Id": "load.test"})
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
    assert client.get("/audit/verify").json() == {
        "valid": True,
        "entries_checked": PARALLEL_REQUESTS,
        "first_invalid_entry_id": None,
    }
