"""The Directory port: how a module asks whether another module's record exists (ADR-0005).

In the monolith the answer is a function call; between services it is an HTTP call made
with the caller's own token.
"""

import logging
import socket
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import select

from hms.main import LocalDirectory
from hms.modules.admissions.models import Admission, Bed
from hms.modules.scheduling.models import Appointment
from hms.services.http_directory import HttpDirectory
from hms.shared.errors import ServiceUnavailableError
from hms.shared.outbox import OutboxMessage
from tests.conftest import (
    DEFAULT_HEADERS,
    add_practitioner,
    auth_headers,
    register_patient,
    tomorrow_at,
)
from tests.test_admissions import admit
from tests.test_services import in_memory, rows, service_app

NOWHERE = "http://127.0.0.1:9"  # nothing listens on the discard port
LIMIT_SECONDS = 3.0  # Review Focus 5

Answer = Callable[[str, dict[str, str]], tuple[int, bytes]]


@contextmanager
def stub_service(answer: Answer) -> Iterator[str]:
    """A real HTTP server on a local port. `answer(path, headers)` gives status and body."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status, body = answer(self.path, dict(self.headers.items()))
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    class Server(ThreadingHTTPServer):
        request_queue_size = 64  # the default, 5, drops connections made together

    server = Server(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.handle_error = lambda *args: None  # the client gave up on a slow answer
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def hanging_service() -> Iterator[str]:
    """Accepts the connection, reads the request and never answers."""
    released = threading.Event()

    def never(path: str, headers: dict[str, str]) -> tuple[int, bytes]:
        released.wait(30)
        return 500, b""

    with stub_service(never) as url:
        try:
            yield url
        finally:
            released.set()


@contextmanager
def served(app: Any, port: int = 0) -> Iterator[str]:
    """The app behind a real uvicorn server, one asyncio task per request as in production."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(10)


@contextmanager
def admissions_service(patients_url: str, scheduling_url: str = NOWHERE) -> Iterator[TestClient]:
    settings = in_memory(patients_url=patients_url, scheduling_url=scheduling_url)
    app = service_app("admissions", settings)
    with TestClient(app, headers=DEFAULT_HEADERS) as client:
        yield client
    app.state.db.engine.dispose()


def free_bed(client: TestClient) -> str:
    ward = client.post("/wards", json={"code": "GEN", "name": "General", "ward_type": "general"})
    bed = client.post(f"/wards/{ward.json()['id']}/beds", json={"label": "A1"})
    assert bed.status_code == 201, bed.text
    return bed.json()["id"]


def admission(bed_id: str, patient_id: str = "p1", **extra: str) -> dict[str, str]:
    return {"patient_id": patient_id, "bed_id": bed_id, "reason": "chest pain"} | extra


def assert_nothing_admitted(client: TestClient) -> None:
    assert rows(client.app, Admission) == 0
    assert rows(client.app, OutboxMessage) == 0
    with client.app.state.db.session_factory() as session:
        assert session.scalar(select(Bed.status)) == "available"


def mock_directory(handler: Callable[[httpx.Request], httpx.Response]) -> HttpDirectory:
    return HttpDirectory(
        "http://patients:8000",
        "http://scheduling:8000",
        "http://admissions:8000",
        2.0,
        lambda: "the-token",
        transport=httpx.MockTransport(handler),
    )


# --- HttpDirectory on its own -------------------------------------------------


def test_http_directory_answers_from_the_callee():
    requests: list[httpx.Request] = []

    def callee(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"exists": request.url.host == "patients"})

    directory = mock_directory(callee)

    assert directory.patient_exists(None, "p1") is True
    assert directory.practitioner_exists(None, "d1") is False
    assert directory.patient_is_admitted(None, "p1") is False
    assert [str(request.url) for request in requests] == [
        "http://patients:8000/internal/patients/p1/exists",
        "http://scheduling:8000/internal/practitioners/d1/exists",
        "http://admissions:8000/internal/admitted-patients/p1/exists",
    ]
    assert {request.headers["Authorization"] for request in requests} == {"Bearer the-token"}


@pytest.mark.parametrize(
    ("record_id", "path"),
    [("a?b", b"/internal/patients/a%3Fb/exists"), ("a#b", b"/internal/patients/a%23b/exists")],
)
def test_an_id_cannot_change_the_url(record_id, path):
    paths: list[bytes] = []

    def callee(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.raw_path)
        return httpx.Response(200, json={"exists": False})

    assert mock_directory(callee).patient_exists(None, record_id) is False
    assert paths == [path]


@pytest.mark.parametrize("record_id", ["..", ".", "a/b", "../practitioners/d1"])
def test_an_id_that_is_not_one_path_segment_names_no_record(record_id):
    def callee(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"called {request.url}")

    assert mock_directory(callee).patient_exists(None, record_id) is False


def test_hanging_callee_times_out():
    def callee(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("no answer", request=request)

    with pytest.raises(ServiceUnavailableError) as error:
        mock_directory(callee).patient_exists(None, "p1")

    assert error.value.message == "The patients service is unavailable. Try again."


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={"detail": "no"}),
        httpx.Response(404),
        httpx.Response(500),
        httpx.Response(503),
        httpx.Response(302, headers={"Location": "http://elsewhere/"}),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"exists": "false"}),
    ],
    ids=["401", "404", "500", "503", "302", "not-json", "list", "no-key", "not-bool"],
)
def test_anything_but_a_clear_answer_is_unavailable_and_not_retried(response):
    calls: list[httpx.Request] = []

    def callee(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return response

    with pytest.raises(ServiceUnavailableError) as error:
        mock_directory(callee).practitioner_exists(None, "d1")

    assert error.value.message == "The scheduling service is unavailable. Try again."
    assert len(calls) == 1


def test_the_token_is_never_logged(caplog):
    caplog.set_level(logging.DEBUG)
    with stub_service(lambda path, headers: (401, b"")) as url:
        directory = HttpDirectory(url, url, url, 2.0, lambda: "secret-token")
        with pytest.raises(ServiceUnavailableError):
            directory.patient_exists(None, "p1")
        directory.close()

    assert "patients service" in caplog.text
    assert "secret-token" not in caplog.text


# --- A callee that is down or hangs (Review Focus 5) --------------------------


@pytest.mark.parametrize("callee", ["down", "hanging"])
def test_unreachable_callee_gives_503_and_saves_nothing(callee):
    server = nullcontext(NOWHERE) if callee == "down" else hanging_service()
    with server as url, admissions_service(url) as client:
        bed_id = free_bed(client)

        started = time.monotonic()
        response = client.post("/admissions", json=admission(bed_id))
        elapsed = time.monotonic() - started

        print(f"patients {callee}: 503 in {elapsed:.2f}s")
        assert response.status_code == 503, response.text
        assert response.headers["Retry-After"] == "1"
        assert response.json()["detail"] == "The patients service is unavailable. Try again."
        assert elapsed < LIMIT_SECONDS
        assert_nothing_admitted(client)


def test_a_stalled_name_lookup_is_inside_the_time_limit(monkeypatch):
    """On a Docker network the name of a stopped service took 3.9 s to fail, and no httpx
    timeout covers the lookup."""
    look_up = socket.getaddrinfo

    def stalled(host, *args, **kwargs):
        if host in ("patients.invalid", b"patients.invalid"):
            time.sleep(4)
            raise socket.gaierror("Name or service not known")
        return look_up(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", stalled)
    with admissions_service("http://patients.invalid:8000") as client:
        bed_id = free_bed(client)

        started = time.monotonic()
        response = client.post("/admissions", json=admission(bed_id))
        elapsed = time.monotonic() - started

        print(f"patients name lookup stalled: 503 in {elapsed:.2f}s")
        assert response.status_code == 503, response.text
        assert elapsed < LIMIT_SECONDS
        assert_nothing_admitted(client)


@pytest.mark.parametrize("patients_delay", [0.0, 1.5])
def test_both_checks_together_answer_within_the_limit(patients_delay):
    """The first call may use most of the time, so the second gets only what is left."""

    def patients(path: str, headers: dict[str, str]) -> tuple[int, bytes]:
        time.sleep(patients_delay)
        return 200, b'{"exists": true}'

    with (
        stub_service(patients) as patients_url,
        hanging_service() as scheduling_url,
        admissions_service(patients_url, scheduling_url) as client,
    ):
        bed_id = free_bed(client)

        started = time.monotonic()
        response = client.post(
            "/admissions", json=admission(bed_id, attending_practitioner_id="d1")
        )
        elapsed = time.monotonic() - started

        print(f"patients after {patients_delay}s, scheduling hanging: 503 in {elapsed:.2f}s")
        assert response.status_code == 503, response.text
        assert response.json()["detail"] == "The scheduling service is unavailable. Try again."
        assert elapsed < LIMIT_SECONDS
        assert_nothing_admitted(client)


def test_each_request_gets_the_full_time_limit():
    def slow(path: str, headers: dict[str, str]) -> tuple[int, bytes]:
        time.sleep(0.8)
        return 200, b'{"exists": false}'

    with stub_service(slow) as url, admissions_service(url) as client:
        bed_id = free_bed(client)
        statuses = [
            client.post("/admissions", json=admission(bed_id)).status_code for _ in range(3)
        ]

    assert statuses == [404, 404, 404]


@pytest.mark.parametrize("trouble", ["errors", "hangs"])
def test_the_same_directory_succeeds_once_the_callee_answers_again(trouble):
    healthy, released = threading.Event(), threading.Event()

    def answer(path: str, headers: dict[str, str]) -> tuple[int, bytes]:
        if healthy.is_set():
            return 200, b'{"exists": true}'
        if trouble == "hangs":
            released.wait(30)
        return 500, b""

    with stub_service(answer) as url:
        # One thread and two connections: anything a failed call keeps hold of shows.
        directory = HttpDirectory(url, NOWHERE, NOWHERE, 1.0, lambda: "token", max_connections=1)
        try:
            for _ in range(3):
                with pytest.raises(ServiceUnavailableError):
                    directory.patient_exists(None, "p1")

            healthy.set()

            assert directory.patient_exists(None, "p1") is True
        finally:
            released.set()
            directory.close()


def test_booking_with_patients_down_gives_503_and_saves_nothing():
    app = service_app("scheduling", in_memory(patients_url=NOWHERE))
    with TestClient(app, headers=DEFAULT_HEADERS) as client:
        practitioner = add_practitioner(client)
        saved = rows(app, OutboxMessage)

        response = client.post(
            "/appointments",
            json={
                "patient_id": "p1",
                "practitioner_id": practitioner["id"],
                "start_at": tomorrow_at(10).isoformat(),
                "reason": "check-up",
            },
        )

        assert response.status_code == 503, response.text
        assert response.headers["Retry-After"] == "1"
        assert rows(app, Appointment) == 0
        assert rows(app, OutboxMessage) == saved
    app.state.db.engine.dispose()


def booking(patient_id: str, practitioner_id: str) -> dict[str, str]:
    return {
        "patient_id": patient_id,
        "practitioner_id": practitioner_id,
        "start_at": tomorrow_at(10).isoformat(),
        "reason": "check-up",
    }


def test_booking_while_patients_hangs_gives_503_and_saves_nothing():
    with hanging_service() as url:
        app = service_app("scheduling", in_memory(patients_url=url))
        with TestClient(app, headers=DEFAULT_HEADERS) as client:
            practitioner = add_practitioner(client)
            saved = rows(app, OutboxMessage)

            started = time.monotonic()
            response = client.post("/appointments", json=booking("p1", practitioner["id"]))
            elapsed = time.monotonic() - started

            print(f"patients hanging: booking got 503 in {elapsed:.2f}s")
            assert response.status_code == 503, response.text
            assert response.headers["Retry-After"] == "1"
            assert response.json()["detail"] == "The patients service is unavailable. Try again."
            assert elapsed < LIMIT_SECONDS
            assert rows(app, Appointment) == 0
            assert rows(app, OutboxMessage) == saved
        app.state.db.engine.dispose()


@pytest.mark.parametrize("callee", ["down", "hanging"])
def test_booking_without_an_answer_from_admissions_gives_503_and_saves_nothing(callee):
    admissions = nullcontext(NOWHERE) if callee == "down" else hanging_service()
    with (
        stub_service(lambda path, headers: (200, b'{"exists": true}')) as patients_url,
        admissions as admissions_url,
    ):
        settings = in_memory(patients_url=patients_url, admissions_url=admissions_url)
        app = service_app("scheduling", settings)
        with TestClient(app, headers=DEFAULT_HEADERS) as client:
            practitioner = add_practitioner(client)
            saved = rows(app, OutboxMessage)

            started = time.monotonic()
            response = client.post("/appointments", json=booking("p1", practitioner["id"]))
            elapsed = time.monotonic() - started

            assert response.status_code == 503, response.text
            assert response.headers["Retry-After"] == "1"
            assert response.json()["detail"] == "The admissions service is unavailable. Try again."
            assert elapsed < LIMIT_SECONDS
            assert rows(app, Appointment) == 0
            assert rows(app, OutboxMessage) == saved
        app.state.db.engine.dispose()


# --- The caller's token -------------------------------------------------------


def test_the_callee_receives_each_callers_own_token():
    received: dict[str, str] = {}

    def patients(path: str, headers: dict[str, str]) -> tuple[int, bytes]:
        time.sleep(0.05)  # keep requests overlapping
        received[path.split("/")[3]] = headers["Authorization"]
        return 200, b'{"exists": false}'

    callers = {name: auth_headers(f"dr.{name}", "doctor") for name in ("alice", "bob")}
    assert callers["alice"] != callers["bob"]

    with stub_service(patients) as patients_url:
        app = service_app("admissions", in_memory(patients_url=patients_url))
        with served(app) as url, httpx.Client(base_url=url, trust_env=False) as client:

            def admit(number: int) -> tuple[str, str, int]:
                name = ("alice", "bob")[number % 2]
                patient_id = f"{name}-{number}"
                response = client.post(
                    "/admissions",
                    json=admission("b1", patient_id),
                    headers=callers[name],
                    timeout=20,
                )
                return patient_id, name, response.status_code

            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(admit, range(40)))

    assert {status for _, _, status in results} == {404}
    assert received == {
        patient_id: callers[name]["Authorization"] for patient_id, name, _ in results
    }


# --- The services together ----------------------------------------------------


def test_admitting_and_booking_across_real_services():
    patients_app = service_app("patients")
    scheduling_settings = in_memory()
    with socket.socket() as free:  # Scheduling and Admissions each need the other's address
        free.bind(("127.0.0.1", 0))
        admissions_port = free.getsockname()[1]
    with served(patients_app) as patients_url:
        scheduling_settings.patients_url = patients_url
        scheduling_settings.admissions_url = f"http://127.0.0.1:{admissions_port}"
        scheduling_app = service_app("scheduling", scheduling_settings)
        with (
            served(scheduling_app) as scheduling_url,
            admissions_service(patients_url, scheduling_url) as admissions,
            served(admissions.app, admissions_port),
            httpx.Client(headers=DEFAULT_HEADERS, trust_env=False) as client,
        ):
            patients = TestClient(patients_app, headers=DEFAULT_HEADERS)
            patient = register_patient(patients)
            doctor = client.post(
                f"{scheduling_url}/practitioners",
                json={"full_name": "Dr. Ali Raza", "specialty": "Cardiology"},
            ).json()
            bed_id = free_bed(admissions)

            unknown = admissions.post("/admissions", json=admission(bed_id, str(uuid4())))
            assert unknown.status_code == 404, unknown.text

            admitted = admissions.post(
                "/admissions",
                json=admission(bed_id, patient["id"], attending_practitioner_id=doctor["id"]),
            )
            assert admitted.status_code == 201, admitted.text

            # A receptionist may not read admissions, but may book.
            book = partial(
                client.post,
                f"{scheduling_url}/appointments",
                json={
                    "patient_id": patient["id"],
                    "practitioner_id": doctor["id"],
                    "start_at": tomorrow_at(10).isoformat(),
                    "reason": "check-up",
                },
                headers=auth_headers("desk", "receptionist"),
            )
            refused = book()
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"] == "Patient is currently admitted"

            discharged = admissions.post(
                f"/admissions/{admitted.json()['id']}/discharge", json={"disposition": "home"}
            )
            assert discharged.status_code == 200, discharged.text
            booked = book()
            assert booked.status_code == 201, booked.text


def test_the_http_client_is_closed_on_shutdown():
    app = service_app("admissions")
    with TestClient(app):
        assert not app.state.directory.is_closed
    assert app.state.directory.is_closed


# --- The internal routes ------------------------------------------------------


def admitted_patient(client: TestClient) -> dict[str, str]:
    client.app.state.directory = RecordingDirectory()
    stay = admit(client, "p1", free_bed(client))
    assert stay.status_code == 201, stay.text
    return {"id": "p1"}


@pytest.mark.parametrize(
    ("service", "path", "create"),
    [
        ("patients", "/internal/patients/{}/exists", register_patient),
        ("scheduling", "/internal/practitioners/{}/exists", add_practitioner),
        ("admissions", "/internal/admitted-patients/{}/exists", admitted_patient),
    ],
)
def test_internal_existence_route(service, path, create):
    app = service_app(service)
    with TestClient(app, headers=DEFAULT_HEADERS) as client:
        record = create(client)
        events = rows(app, OutboxMessage)
        no_roles = auth_headers("nobody")

        found = client.get(path.format(record["id"]), headers=no_roles)
        assert found.status_code == 200, found.text
        assert found.json() == {"exists": True}
        assert client.get(path.format("missing")).json() == {"exists": False}
        assert client.get(path.format("x"), headers={"Authorization": ""}).status_code == 401
        assert (
            client.get(path.format("x"), headers={"Authorization": "Bearer no"}).status_code == 401
        )
        assert rows(app, OutboxMessage) == events  # no audit event
        assert not [p for p in app.openapi()["paths"] if p.startswith("/internal")]
    app.state.db.engine.dispose()


@pytest.mark.parametrize(
    "path",
    [
        "/internal/patients/x/exists",
        "/internal/practitioners/x/exists",
        "/internal/admitted-patients/x/exists",
    ],
)
def test_the_monolith_has_no_internal_routes(client, path):
    assert client.get(path).status_code == 404


# --- The monolith -------------------------------------------------------------


class RecordingDirectory:
    """Stands in for the HTTP directory, which never touches the session: records whether a
    database transaction was open each time it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, bool]] = []

    def patient_exists(self, session, patient_id):
        self.asked.append(("patient", session.in_transaction()))
        return True

    def practitioner_exists(self, session, practitioner_id):
        self.asked.append(("practitioner", session.in_transaction()))
        return True

    def patient_is_admitted(self, session, patient_id):
        self.asked.append(("admitted", session.in_transaction()))
        return False


def test_scheduling_holds_no_open_transaction_while_it_asks():
    app = service_app("scheduling")
    with TestClient(app, headers=DEFAULT_HEADERS) as client:
        spy = app.state.directory = RecordingDirectory()
        practitioner = add_practitioner(client)

        response = client.post("/appointments", json=booking("p1", practitioner["id"]))

        assert response.status_code == 201, response.text
        assert spy.asked == [("patient", False), ("admitted", False)]
    app.state.db.engine.dispose()


def test_admissions_holds_no_open_transaction_during_either_check():
    with admissions_service(NOWHERE) as client:
        spy = client.app.state.directory = RecordingDirectory()
        bed_id = free_bed(client)

        response = client.post(
            "/admissions", json=admission(bed_id, attending_practitioner_id="d1")
        )

        assert response.status_code == 201, response.text
        assert spy.asked == [("patient", False), ("practitioner", False)]


class SpyDirectory(LocalDirectory):
    """Records whether the request had begun a database transaction when it asked."""

    def __init__(self) -> None:
        self.in_transaction: list[bool] = []

    def patient_exists(self, session, patient_id):
        self.in_transaction.append(session.in_transaction())
        return super().patient_exists(session, patient_id)


def test_no_database_lock_is_held_while_the_directory_is_asked(client):
    spy = client.app.state.directory = SpyDirectory()
    patient = register_patient(client)
    doctor = add_practitioner(client)

    client.post("/admissions", json=admission(free_bed(client), patient["id"]))
    client.post(
        "/appointments",
        json={
            "patient_id": patient["id"],
            "practitioner_id": doctor["id"],
            "start_at": tomorrow_at(10).isoformat(),
            "reason": "check-up",
        },
    )

    assert spy.in_transaction == [False, False]
