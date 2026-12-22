"""The end-to-end suite runs against a stack that is already up, one version at a time:

    python loadtests/prepare_stack.py --version <m-sync|m-async|ms>
    HMS_E2E_BASE_URL=http://127.0.0.1:8100 HMS_E2E_VERSION=<the same> pytest tests/e2e -v

Without HMS_E2E_BASE_URL every test here is skipped. The tests make their own synthetic
patients, practitioners and wards, so they can be run again on the same stack.
"""

import os
import time
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from tests.e2e import support
from tests.e2e.support import Config, DemoAuth, eventually

# How long duplicates are watched for: once the expected audit entries have been seen, they
# are read again after 1 s. A second copy that arrives later than that goes unnoticed.
STRAGGLER_SECONDS = 1.0


@pytest.fixture(scope="session", autouse=True)
def stack() -> Config:
    try:
        config = support.configuration(os.environ)
    except ValueError as error:
        pytest.fail(str(error), pytrace=False)
    if config is None:
        pytest.skip("set HMS_E2E_BASE_URL to run the end-to-end tests")
    problem = support.mismatch(config, support.running_services(), support.GATEWAY_ADDRESS)
    if problem:
        pytest.fail(problem, pytrace=False)
    return config


class Hospital:
    """The system as its staff use it: one client per role, plus the few set-up steps."""

    def __init__(self, config: Config) -> None:
        self.version = config.version
        self.strict = config.version == "m-sync"  # everything is done when the response is
        self._clients = {
            role: httpx.Client(
                base_url=config.base_url, auth=DemoAuth(role), timeout=30, trust_env=False
            )
            for role in ("receptionist", "nurse", "doctor", "admin", "billing", "auditor")
        }
        self.receptionist = self._clients["receptionist"]
        self.nurse = self._clients["nurse"]
        self.doctor = self._clients["doctor"]
        self.admin = self._clients["admin"]
        self.billing = self._clients["billing"]
        self.auditor = self._clients["auditor"]

    def close(self) -> None:
        for client in self._clients.values():
            client.close()

    def check(self, assertion: Any, timeout: float = 5.0) -> Any:
        """In M-sync `assertion` must hold now; elsewhere it must come to hold."""
        if self.strict:
            value = assertion()
            assert value, f"not true at once: {value!r}"
            return value
        return eventually(assertion, timeout=timeout)

    def patient(self) -> dict:
        unique = uuid.uuid4().hex[:12]
        return created(
            self.receptionist.post(
                "/patients",
                json={
                    "given_name": "Synthetic",
                    "family_name": f"Endtoend{unique}",
                    "birth_date": "1980-01-01",
                    "gender": "female",
                },
            )
        )

    def practitioner(self) -> dict:
        body = {"full_name": f"Dr Synthetic {uuid.uuid4().hex[:8]}", "specialty": "General"}
        return created(self.admin.post("/practitioners", json=body))

    def audit_trail(self, patient_id: str) -> list[dict]:
        response = self.auditor.get("/audit", params={"subject_id": patient_id, "limit": 500})
        return ok(response)

    def assert_audited(self, patient_id: str, *expected: tuple[str, str]) -> None:
        """The patient's audit entries are exactly these (event name, actor) pairs: none
        missing, none twice and no others. Outside M-sync duplicates are watched for only
        1 s after the entries appear."""

        def exact() -> bool:
            trail = self.audit_trail(patient_id)
            found = Counter((entry["event_name"], entry["actor"]) for entry in trail)
            assert found == Counter(expected), f"audit trail is {sorted(found.elements())}"
            return True

        self.check(exact)
        if not self.strict:
            time.sleep(STRAGGLER_SECONDS)
            exact()
        assert ok(self.auditor.get("/audit/verify"))["valid"] is True

    def accounts(self, patient_id: str) -> list[dict]:
        return ok(self.billing.get("/billing/accounts", params={"patient_id": patient_id}))


def ok(response: httpx.Response, status: int = 200) -> Any:
    assert response.status_code == status, (
        f"{response.request.method} {response.request.url.path} gave "
        f"{response.status_code}: {response.text}"
    )
    return response.json()


def created(response: httpx.Response) -> Any:
    return ok(response, 201)


def booking(patient_id: str, practitioner_id: str) -> dict:
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=30)
    return {
        "patient_id": patient_id,
        "practitioner_id": practitioner_id,
        "start_at": start.isoformat(),
        "reason": "Synthetic check-up",
    }


class Ward:
    """A ward of this test's own, so that no test depends on which beds are free."""

    def __init__(self, hospital: Hospital, ward_type: str) -> None:
        self.hospital = hospital
        code = f"E2E{uuid.uuid4().hex[:10]}"
        self.id = created(
            hospital.admin.post("/wards", json={"code": code, "name": code, "ward_type": ward_type})
        )["id"]
        self.beds = [
            created(hospital.admin.post(f"/wards/{self.id}/beds", json={"label": label}))["id"]
            for label in ("B1", "B2")
        ]

    def free_the_beds(self) -> None:
        """Cancel whatever stay a failed test left here and mark every bed clean."""
        left = ok(
            self.hospital.doctor.get(
                "/admissions", params={"ward_id": self.id, "status": "admitted"}
            )
        )
        for stay in left:
            ok(
                self.hospital.doctor.post(
                    f"/admissions/{stay['id']}/cancel", json={"reason": "End-to-end clean-up"}
                )
            )
        for bed in ok(self.hospital.nurse.get(f"/wards/{self.id}/beds")):
            if bed["status"] != "available":
                ok(
                    self.hospital.nurse.post(
                        f"/beds/{bed['id']}/status", json={"status": "available"}
                    )
                )


@pytest.fixture(scope="session")
def hospital(stack: Config) -> Iterator[Hospital]:
    hospital = Hospital(stack)
    yield hospital
    hospital.close()


@pytest.fixture
def make_ward(hospital: Hospital) -> Iterator[Any]:
    wards: list[Ward] = []

    def make(ward_type: str = "general") -> Ward:
        wards.append(Ward(hospital, ward_type))
        return wards[-1]

    yield make
    support.free_every_ward(wards)
