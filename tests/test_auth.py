"""Authentication and role-based access control."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from hms.shared.auth import JwksTokenVerifier
from hms.shared.errors import ServiceUnavailableError
from tests.conftest import auth_headers, drain_outbox_into_audit, make_token, register_patient

PUBLIC_PATHS = {"/health"}
EXAMPLE_IDS = {
    "{patient_id}": "p1",
    "{appointment_id}": "a1",
    "{admission_id}": "a1",
    "{ward_id}": "w1",
    "{bed_id}": "b1",
    "{account_id}": "acc1",
    "{code}": "ADMISSION",
}


def api_operations(client: TestClient) -> set[tuple[str, str]]:
    """Every (METHOD, path) the API exposes, from its OpenAPI schema, with example IDs."""
    operations = set()
    for path, methods in client.app.openapi()["paths"].items():
        if path in PUBLIC_PATHS:
            continue
        for placeholder, example in EXAMPLE_IDS.items():
            path = path.replace(placeholder, example)
        operations |= {(method.upper(), path) for method in methods}
    return operations


def anonymous(client: TestClient) -> TestClient:
    return TestClient(client.app)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- Authentication: is the token genuine? -------------------------------------


def test_every_endpoint_requires_a_token(client):
    """Fitness test: a new route can't be accidentally left public."""
    anon = anonymous(client)
    operations = api_operations(client)
    for method, path in operations:
        assert anon.request(method, path).status_code == 401, f"{method} {path} is not protected"
    assert len(operations) == len(ACCESS_MATRIX)


def test_missing_token_gets_401_with_bearer_challenge(client):
    response = anonymous(client).get("/patients", params={"q": "khan"})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json() == {"error": "AuthenticationError", "detail": "Missing bearer token"}


def test_health_stays_public(client):
    assert anonymous(client).get("/health").status_code == 200


@pytest.mark.parametrize(
    ("description", "token"),
    [
        (
            "signed by someone else's key",
            make_token(
                "mallory",
                ("doctor",),
                key=rsa.generate_private_key(public_exponent=65537, key_size=2048),
            ),
        ),
        ("issued by another server", make_token("mallory", ("doctor",), iss="https://evil.test")),
        ("meant for another API", make_token("mallory", ("doctor",), aud="billing-api")),
        (
            "expired",
            make_token(
                "mallory",
                ("doctor",),
                iat=datetime.now(UTC) - timedelta(hours=2),
                exp=datetime.now(UTC) - timedelta(hours=1),
            ),
        ),
        ("unsigned (alg=none)", jwt.encode({"sub": "x"}, key=None, algorithm="none")),
        ("not a JWT at all", "hello"),
    ],
)
def test_forged_or_unusable_tokens_are_rejected(client, description, token):
    response = anonymous(client).get("/patients", params={"q": "khan"}, headers=bearer(token))

    assert response.status_code == 401, description


def test_expired_token_says_so(client):
    past = datetime.now(UTC) - timedelta(hours=1)
    token = make_token("dr.late", ("doctor",), iat=past - timedelta(hours=1), exp=past)

    response = anonymous(client).get("/patients", params={"q": "x"}, headers=bearer(token))

    assert response.json()["detail"] == "Access token has expired"


def test_identity_provider_outage_is_a_503_not_a_401(client):
    """Fault isolation: an unreachable Keycloak must not look like a bad password."""
    verifier = JwksTokenVerifier(
        "http://127.0.0.1:9/realms/hms/protocol/openid-connect/certs",
        issuer="x",
        audience="y",
    )

    with pytest.raises(ServiceUnavailableError):
        verifier.verify(make_token("dr.ali", ("doctor",)))


# --- Audit identity --------------------------------------------------------------


def test_audit_actor_comes_from_the_token_and_cannot_be_spoofed(client):
    headers = auth_headers("reception.rita", "receptionist") | {"X-Actor-Id": "someone.else"}
    response = anonymous(client).post(
        "/patients",
        headers=headers,
        json={
            "given_name": "Hina",
            "family_name": "Malik",
            "birth_date": "1992-07-01",
            "gender": "female",
        },
    )
    assert response.status_code == 201

    drain_outbox_into_audit(client.app)
    trail = client.get("/audit", params={"subject_id": response.json()["id"]}).json()

    assert [e["actor"] for e in trail] == ["reception.rita"]


# --- Authorisation: may this role do this? ---------------------------------------

# (method, path, roles allowed). IDs don't need to exist: an allowed caller gets past
# the role check and then hits a 404 or 422, a forbidden caller stops at 403.
ACCESS_MATRIX = [
    ("POST", "/patients", {"receptionist"}),
    ("GET", "/patients?q=khan", {"receptionist", "nurse", "doctor"}),
    ("GET", "/patients/p1", {"receptionist", "nurse", "doctor"}),
    ("GET", "/patients/p1/fhir", {"nurse", "doctor"}),
    ("POST", "/practitioners", {"admin"}),
    ("GET", "/practitioners", {"receptionist", "nurse", "doctor", "admin"}),
    ("POST", "/appointments", {"receptionist", "doctor"}),
    ("POST", "/appointments/a1/cancel", {"receptionist", "doctor"}),
    ("GET", "/appointments?practitioner_id=x&day=2030-01-01", {"receptionist", "nurse", "doctor"}),
    ("POST", "/wards", {"admin"}),
    ("GET", "/wards", {"receptionist", "nurse", "doctor", "admin"}),
    ("POST", "/wards/w1/beds", {"admin"}),
    ("GET", "/wards/w1/beds", {"receptionist", "nurse", "doctor", "admin"}),
    ("POST", "/beds/b1/status", {"nurse", "admin"}),
    ("POST", "/admissions", {"doctor"}),
    ("GET", "/admissions", {"receptionist", "nurse", "doctor"}),
    ("GET", "/admissions/a1", {"receptionist", "nurse", "doctor"}),
    ("POST", "/admissions/a1/transfer", {"doctor", "nurse"}),
    ("POST", "/admissions/a1/discharge", {"doctor"}),
    ("POST", "/admissions/a1/cancel", {"doctor"}),
    ("GET", "/billing/accounts", {"billing"}),
    ("GET", "/billing/accounts/acc1", {"billing"}),
    ("POST", "/billing/accounts/acc1/payments", {"billing"}),
    ("GET", "/billing/tariffs", {"billing", "admin"}),
    ("PUT", "/billing/tariffs/ADMISSION", {"admin"}),
    ("GET", "/audit", {"auditor"}),
    ("GET", "/audit/verify", {"auditor"}),
]
ROLES = ("receptionist", "nurse", "doctor", "admin", "auditor", "billing")


def test_access_matrix_covers_every_route(client):
    """A new endpoint fails this test until its roles are decided and listed above."""
    documented = {(method, path.split("?")[0]) for method, path, _ in ACCESS_MATRIX}
    assert documented == api_operations(client)


@pytest.mark.parametrize(("method", "path", "allowed"), ACCESS_MATRIX)
def test_each_role_can_do_only_its_own_job(client, method, path, allowed):
    anon = anonymous(client)
    for role in ROLES:
        status = anon.request(method, path, headers=auth_headers(f"{role}.user", role)).status_code
        if role in allowed:
            assert status not in (401, 403), f"{role} should be allowed {method} {path}"
        else:
            assert status == 403, f"{role} must be denied {method} {path}, got {status}"


def test_admin_runs_the_hospital_but_cannot_read_patient_records(client):
    patient = register_patient(client)
    admin = auth_headers("admin.sam", "admin")

    assert (
        anonymous(client)
        .post(
            "/wards", headers=admin, json={"code": "W9", "name": "New Ward", "ward_type": "general"}
        )
        .status_code
        == 201
    )
    assert anonymous(client).get(f"/patients/{patient['id']}", headers=admin).status_code == 403


def test_denied_access_reveals_nothing_and_leaves_no_trace(client):
    patient = register_patient(client)
    auditor = auth_headers("auditor.ana", "auditor")

    response = anonymous(client).get(f"/patients/{patient['id']}", headers=auditor)

    assert response.status_code == 403
    assert "Khan" not in response.text
    # The forbidden view was never recorded as a view.
    drain_outbox_into_audit(client.app)
    trail = client.get("/audit", params={"subject_id": patient["id"]}).json()
    assert [e["event_name"] for e in trail] == ["PatientRegistered"]


def test_the_suites_own_tokens_outlast_a_slow_run():
    """DEFAULT_HEADERS is signed once, at import: a five-minute token expired during a slow
    PostgreSQL run and failed whatever tests came after."""
    claims = jwt.decode(make_token("dr.test", ()), options={"verify_signature": False})

    assert claims["exp"] - claims["iat"] >= 3600
