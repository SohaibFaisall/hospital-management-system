"""A day of hospital traffic, as a Locust load test.

Each simulated staff member repeatedly does one of the tasks below, weighted by
how often that kind of work happens. Every request carries a real Keycloak token
for the right role, so authentication and authorisation are part of what's
measured. Only synthetic data is used (ADR-0004).

The same file will drive Phase 2 (microservices) unchanged: only --host differs.

    locust -f loadtests/locustfile.py --host http://127.0.0.1:8000
"""

import itertools
import random
import threading
import time
import uuid
from collections import deque
from datetime import UTC, datetime, timedelta

import httpx
from locust import FastHttpUser, between, events, task
from locust.exception import StopUser

KEYCLOAK_TOKEN_URL = "http://127.0.0.1:8080/realms/hms/protocol/openid-connect/token"
DEMO_PASSWORD = "hms-demo"  # local, synthetic-only demo realm
TOKEN_REFRESH_SECONDS = 240  # access tokens live 300 s

STAFF = {
    "receptionist": "reception.rita",
    "nurse": "nurse.joy",
    "doctor": "dr.ali",
    "admin": "admin.sam",
    "billing": "billing.bea",
}
LOAD_TEST_BEDS = 80
SEARCH_TERMS = ("an", "ar", "el", "er", "in", "on", "ri", "son", "ez", "ll")
# Searches capped at 100 results each; enough distinct fragments reach most patients.
PRELOAD_TERMS = tuple(a + b for a in "aeiou" for b in "lnrst") + SEARCH_TERMS


# --- Shared state, prepared once per run --------------------------------------


class Tokens:
    """One token per demo user, refreshed before it expires."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def header(self, role: str) -> dict[str, str]:
        username = STAFF[role]
        with self._lock:
            token, fetched_at = self._cache.get(username, ("", 0.0))
            if time.monotonic() - fetched_at > TOKEN_REFRESH_SECONDS:
                response = httpx.post(
                    KEYCLOAK_TOKEN_URL,
                    data={
                        "grant_type": "password",
                        "client_id": "hms-web",
                        "username": username,
                        "password": DEMO_PASSWORD,
                    },
                    timeout=10,
                )
                response.raise_for_status()
                token = response.json()["access_token"]
                self._cache[username] = (token, time.monotonic())
        return {"Authorization": f"Bearer {token}"}


TOKENS = Tokens()
PATIENT_IDS: list[str] = []
PRACTITIONER_IDS: list[str] = []
FREE_BEDS: deque[str] = deque()
FREE_INPATIENTS: deque[str] = deque()  # patients reserved for admissions, never double-admitted
APPOINTMENT_SLOTS = itertools.count()
APPOINTMENT_EPOCH = datetime(2030, 1, 1, tzinfo=UTC) + timedelta(days=random.randint(0, 30_000))


@events.test_start.add_listener
def prepare(environment, **_: object) -> None:
    """Load ids of existing synthetic data and create a ward just for this run."""
    host = environment.host
    with httpx.Client(base_url=host, timeout=30) as api:
        ids: set[str] = set()
        for term in PRELOAD_TERMS:
            found = api.get(
                "/patients", params={"q": term, "limit": 100}, headers=TOKENS.header("nurse")
            )
            found.raise_for_status()
            ids.update(p["id"] for p in found.json())
        practitioners = api.get("/practitioners", headers=TOKENS.header("admin")).json()

        # Patients already in a bed (e.g. from an aborted run) are left out of the pool.
        admitted = api.get(
            "/admissions", params={"status": "admitted"}, headers=TOKENS.header("doctor")
        )
        busy = {a["patient_id"] for a in admitted.json()} if admitted.is_success else set()
        pool = sorted(ids - busy)
        random.shuffle(pool)
        reserved = pool[:LOAD_TEST_BEDS]
        PATIENT_IDS[:] = pool[LOAD_TEST_BEDS:]
        FREE_INPATIENTS.extend(reserved)
        PRACTITIONER_IDS[:] = [p["id"] for p in practitioners]

        code = f"LT{uuid.uuid4().hex[:6].upper()}"
        ward = api.post(
            "/wards",
            json={"code": code, "name": f"Load test {code}", "ward_type": "general"},
            headers=TOKENS.header("admin"),
        ).json()
        for n in range(LOAD_TEST_BEDS):
            bed = api.post(
                f"/wards/{ward['id']}/beds", json={"label": f"B{n}"}, headers=TOKENS.header("admin")
            ).json()
            FREE_BEDS.append(bed["id"])

    if len(PATIENT_IDS) < 100 or not PRACTITIONER_IDS:
        raise RuntimeError("Import Synthea patients first: python -m hms.tools.synthea_import")
    print(
        f"Prepared: {len(PATIENT_IDS)} patients, {len(FREE_INPATIENTS)} inpatients, "
        f"{len(PRACTITIONER_IDS)} practitioners, {len(FREE_BEDS)} beds in ward {code}"
    )


# --- Traffic model ------------------------------------------------------------


class HospitalStaff(FastHttpUser):
    """Weights approximate a working day: many reads, fewer writes, rare stays."""

    wait_time = between(0.5, 2.0)

    def as_role(self, role: str) -> dict[str, str]:
        return TOKENS.header(role)

    @task(10)
    def search_patients(self) -> None:
        self.client.get(
            "/patients",
            params={"q": random.choice(SEARCH_TERMS)},
            headers=self.as_role("receptionist"),
            name="GET /patients?q=",
        )

    @task(8)
    def view_patient_record(self) -> None:
        """An audited read: every view writes to the hash-chained audit log."""
        self.client.get(
            f"/patients/{random.choice(PATIENT_IDS)}",
            headers=self.as_role("nurse"),
            name="GET /patients/{id}",
        )

    @task(3)
    def view_fhir_record(self) -> None:
        self.client.get(
            f"/patients/{random.choice(PATIENT_IDS)}/fhir",
            headers=self.as_role("doctor"),
            name="GET /patients/{id}/fhir",
        )

    @task(4)
    def ward_census(self) -> None:
        self.client.get("/wards", headers=self.as_role("nurse"), name="GET /wards")

    @task(3)
    def register_patient(self) -> None:
        suffix = uuid.uuid4().hex[:10]
        self.client.post(
            "/patients",
            json={
                "given_name": f"Load{suffix}",
                "family_name": "Synthetic",
                "birth_date": f"19{random.randint(30, 99)}-0{random.randint(1, 9)}-"
                f"1{random.randint(0, 9)}",
                "gender": random.choice(["female", "male"]),
            },
            headers=self.as_role("receptionist"),
            name="POST /patients",
        )

    @task(3)
    def book_appointment(self) -> None:
        start = APPOINTMENT_EPOCH + timedelta(minutes=5 * next(APPOINTMENT_SLOTS))
        self.client.post(
            "/appointments",
            json={
                "patient_id": random.choice(PATIENT_IDS),
                "practitioner_id": random.choice(PRACTITIONER_IDS),
                "start_at": start.isoformat(),
                "duration_minutes": 5,
            },
            headers=self.as_role("receptionist"),
            name="POST /appointments",
        )

    @task(2)
    def inpatient_stay(self) -> None:
        """Admit, discharge (billing issues the invoice), then clean the bed."""
        try:
            bed_id, patient_id = FREE_BEDS.popleft(), FREE_INPATIENTS.popleft()
        except IndexError:
            return  # every load-test bed is busy; a real ward would queue too
        released = False
        try:
            admitted = self.client.post(
                "/admissions",
                json={"patient_id": patient_id, "bed_id": bed_id, "reason": "Load test stay"},
                headers=self.as_role("doctor"),
                name="POST /admissions",
            )
            if not admitted.ok:
                return
            self.client.post(
                f"/admissions/{admitted.json()['id']}/discharge",
                json={"disposition": "home"},
                headers=self.as_role("doctor"),
                name="POST /admissions/{id}/discharge",
            )
            cleaned = self.client.post(
                f"/beds/{bed_id}/status",
                json={"status": "available"},
                headers=self.as_role("nurse"),
                name="POST /beds/{id}/status",
            )
            released = cleaned.ok
        finally:
            FREE_INPATIENTS.append(patient_id)
            if released:
                FREE_BEDS.append(bed_id)

    @task(2)
    def billing_worklist(self) -> None:
        self.client.get(
            "/billing/accounts",
            params={"status": "invoiced"},
            headers=self.as_role("billing"),
            name="GET /billing/accounts",
        )

    @task(1)
    def take_payment(self) -> None:
        """Settle an invoice. Two clerks picking the same one is a real race: one gets 422."""
        listed = self.client.get(
            "/billing/accounts",
            params={"status": "invoiced", "limit": 20},
            headers=self.as_role("billing"),
            name="GET /billing/accounts",
        )
        if not listed.ok or not listed.json():
            return
        account = random.choice(listed.json())
        with self.client.post(
            f"/billing/accounts/{account['id']}/payments",
            json={"amount_minor": account["balance_minor"], "method": "card"},
            headers=self.as_role("billing"),
            name="POST /billing/accounts/{id}/payments",
            catch_response=True,
        ) as response:
            if response.status_code == 422:
                response.success()  # another clerk got there first: correct behaviour

    def on_start(self) -> None:
        if not PATIENT_IDS:
            raise StopUser()
