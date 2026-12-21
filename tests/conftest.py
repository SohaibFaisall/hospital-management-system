"""Test setup.

By default every test gets a fresh in-memory SQLite database (fast, no Docker needed).
Set HMS_TEST_DATABASE_URL to run the same suite against PostgreSQL. The schema is then
built by the real Alembic migrations, so the migrations are tested too:

    $env:HMS_TEST_DATABASE_URL = "postgresql+psycopg://hms:hms_local_dev@127.0.0.1:5433/hms_test"
    pytest
"""

import os
from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import text

from hms.config import Settings
from hms.main import create_app
from hms.modules.billing.service import seed_default_tariffs
from hms.shared.auth import Role, decode
from hms.shared.db import Database

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.environ.get("HMS_TEST_DATABASE_URL")
# --- Identity: tests act as their own identity provider -------------------------

TEST_ISSUER = "https://keycloak.test/realms/hms"
TEST_AUDIENCE = "hms-api"
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ALL_ROLES = tuple(Role)


class LocalKeyVerifier:
    """Same checks as production (shared `decode`), with a key the tests own."""

    def verify(self, token: str) -> dict[str, Any]:
        return decode(token, SIGNING_KEY.public_key(), TEST_ISSUER, TEST_AUDIENCE)


def make_token(username: str, roles: tuple[str, ...], key: Any = None, **claims: Any) -> str:
    now = datetime.now(UTC)
    payload = {
        "iss": TEST_ISSUER,
        "aud": TEST_AUDIENCE,
        "sub": f"id-{username}",
        "preferred_username": username,
        "realm_access": {"roles": list(roles)},
        "iat": now,
        "exp": now + timedelta(minutes=5),
    } | claims
    return jwt.encode(payload, key or SIGNING_KEY, algorithm="RS256")


def auth_headers(username: str, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(username, roles)}"}


# The default test user holds every role, so functional tests focus on behaviour.
# Role restrictions are tested separately in test_auth.py.
DEFAULT_HEADERS = auth_headers("dr.test", *ALL_ROLES)

TABLES = (
    "outbox, audit_log, billing_processed_events, billing_payments, billing_charge_lines,"
    " billing_stay_segments, billing_accounts, tariffs,"
    " bed_assignments, admissions, beds, wards, appointments, practitioners, patients"
)


@pytest.fixture(scope="session")
def rabbitmq_url() -> str:
    """The Compose broker (`docker compose --profile broker up -d rabbitmq`)."""
    url = os.environ.get("HMS_TEST_RABBITMQ_URL")
    if not url:
        pytest.skip("set HMS_TEST_RABBITMQ_URL to run the RabbitMQ tests")
    return url


@pytest.fixture(scope="session")
def postgres_url() -> str | None:
    """Migrates the PostgreSQL test database once per run, from scratch."""
    if not TEST_DATABASE_URL:
        return None
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.downgrade(config, "base")  # proves every downgrade works...
    command.upgrade(config, "head")  # ...and every upgrade
    return TEST_DATABASE_URL


def reset_database(app: Any) -> None:
    """Empty every table of a PostgreSQL test database and re-seed the tariffs."""
    with app.state.db.engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    with app.state.db.session_factory.begin() as session:
        seed_default_tariffs(session)


@pytest.fixture
def client(postgres_url: str | None) -> Iterator[TestClient]:
    """A test client on an empty database."""
    if postgres_url:
        app = create_app(Settings(database_url=postgres_url), LocalKeyVerifier())
        reset_database(app)
    else:
        settings = Settings(database_url="sqlite://", auto_create_schema=True)
        app = create_app(settings, LocalKeyVerifier())

    with TestClient(app, headers=DEFAULT_HEADERS) as test_client:
        yield test_client
    app.state.db.engine.dispose()


@pytest.fixture
def database(postgres_url: str | None) -> Iterator[Database]:
    """A bare Database (no app) with an empty schema, for the outbox and relay tests."""
    if postgres_url:
        db = Database(postgres_url)
        with db.engine.begin() as connection:
            connection.execute(text("TRUNCATE outbox RESTART IDENTITY"))
    else:
        db = Database("sqlite://")
        db.create_schema()
    yield db
    db.engine.dispose()


def is_postgres(client: TestClient) -> bool:
    return client.app.state.db.engine.dialect.name == "postgresql"


def register_patient(client: TestClient, **overrides: Any) -> dict[str, Any]:
    body = {
        "given_name": "Amina",
        "family_name": "Khan",
        "birth_date": "1990-04-12",
        "gender": "female",
        "phone": "+92 300 1234567",
    } | overrides
    response = client.post("/patients", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def add_practitioner(client: TestClient, **overrides: Any) -> dict[str, Any]:
    body = {"full_name": "Dr. Ali Raza", "specialty": "Cardiology"} | overrides
    response = client.post("/practitioners", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def tomorrow_at(hour: int, minute: int = 0) -> datetime:
    day = (datetime.now(UTC) + timedelta(days=1)).date()
    return datetime.combine(day, time(hour, minute), tzinfo=UTC)
