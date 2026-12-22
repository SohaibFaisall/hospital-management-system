"""The five service entry points: the module code of the monolith, one module per app."""

import importlib
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from hms.config import Settings
from hms.main import create_app
from hms.modules.admissions.events import PatientAdmitted
from hms.modules.audit.models import AuditEntry
from hms.modules.billing.models import BillingAccount, Tariff
from hms.shared.outbox import OutboxMessage
from hms.shared.relay import Relay
from tests.conftest import DEFAULT_HEADERS, LocalKeyVerifier

SERVICES = ("patients", "scheduling", "admissions", "billing", "audit")


def in_memory(**overrides) -> Settings:
    return Settings(database_url="sqlite://", auto_create_schema=True, **overrides)


def service_app(name: str, settings: Settings | None = None, **options) -> FastAPI:
    module = importlib.import_module(f"hms.services.{name}")
    options.setdefault("run_relay", False)
    return module.create_app(settings or in_memory(), LocalKeyVerifier(), **options)


@pytest.fixture
def patients() -> Iterator[TestClient]:
    app = service_app("patients", in_memory(audit_mode="sync"))
    with TestClient(app, headers=DEFAULT_HEADERS) as client:
        yield client
    app.state.db.engine.dispose()


def rows(app: FastAPI, model) -> int:
    with app.state.db.session_factory() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_each_service_exposes_only_its_module_routes():
    monolith = create_app(in_memory(), LocalKeyVerifier(), run_relay=False).openapi()["paths"]
    by_tag: dict[str, dict] = {}
    for path, operations in monolith.items():
        for method, operation in operations.items():
            (tag,) = operation["tags"]
            by_tag.setdefault(tag, {}).setdefault(path, set()).add(method)
    assert set(by_tag) == {*SERVICES, "ops"}

    served: list[str] = []
    for name in SERVICES:
        paths = service_app(name).openapi()["paths"]
        assert paths.pop("/health"), name
        assert {path: set(operations) for path, operations in paths.items()} == by_tag[name], name
        served += paths

    assert len(served) == len(set(served))  # no two services share a path
    assert set(served) == set(monolith) - {"/health"}


@pytest.mark.parametrize("name", SERVICES)
def test_each_service_answers_health_and_maps_domain_errors(name):
    with TestClient(service_app(name)) as client:
        assert client.get("/health").json() == {"status": "ok"}
        path = next(p for p in client.app.openapi()["paths"] if p != "/health" and "{" not in p)
        method = next(iter(client.app.openapi()["paths"][path]))
        assert client.request(method, path).status_code == 401


@pytest.mark.parametrize("audit_mode", ["sync", "async"])
def test_a_service_writes_to_its_outbox_whatever_the_audit_mode(audit_mode):
    app = service_app("patients", in_memory(audit_mode=audit_mode))
    with TestClient(app, headers=DEFAULT_HEADERS) as client:
        body = {"given_name": "Amina", "family_name": "Khan", "birth_date": "1990-04-12"}
        response = client.post("/patients", json=body | {"gender": "female"})
        assert response.status_code == 201, response.text

        with app.state.db.session_factory() as session:
            keys = [row.routing_key for row in session.scalars(select(OutboxMessage))]
    assert keys == ["patients.PatientRegistered"]
    assert rows(app, AuditEntry) == 0  # auditing is the audit worker's job


def test_a_service_runs_a_relay_for_as_long_as_it_serves(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(Relay, "start", lambda self: calls.append("start"))
    monkeypatch.setattr(Relay, "stop", lambda self: calls.append("stop"))

    with TestClient(service_app("patients", in_memory(audit_mode="sync"), run_relay=True)):
        assert calls == ["start"]

    assert calls == ["start", "stop"]


def test_shutdown_is_completed_when_the_relay_fails_to_stop(monkeypatch):
    def stop(self):
        raise RuntimeError("the relay would not stop")

    monkeypatch.setattr(Relay, "start", lambda self: None)
    monkeypatch.setattr(Relay, "stop", stop)
    app = service_app("admissions", run_relay=True)

    with pytest.raises(RuntimeError, match="would not stop"), TestClient(app):
        assert not app.state.directory.is_closed

    assert app.state.directory.is_closed


def test_the_relay_can_be_turned_off(patients):
    assert patients.app.state.relay is None


def test_the_billing_service_leaves_the_saga_to_its_worker():
    app = service_app("billing")
    event = PatientAdmitted(
        admission_id="adm-1",
        patient_id="p1",
        ward_id="w",
        ward_type="general",
        bed_id="b1",
        attending_practitioner_id=None,
    )

    with app.state.db.session_factory.begin() as session:
        app.state.bus.publish(event, session)

    assert rows(app, BillingAccount) == 0


def test_the_billing_service_has_the_default_tariffs_on_a_throwaway_database():
    assert rows(service_app("billing"), Tariff) > 0
