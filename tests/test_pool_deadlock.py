"""Regression test for the deadlock found by the first load test (ADR-0011).

Three limits met in a circle: the audit chain lock (one holder), the thread pool that
runs synchronous endpoints, and the database connection pool. The lock holder still
needed a free thread to serialise its response before it could commit and release
the lock, while every thread was waiting for that lock or for a connection.

FastAPI's TestClient can't reproduce it: each client runs its own event loop and
thread pool. So this test starts a real server with tiny pools, where a burst of
audited reads used to deadlock until the connection pool timed out.

The proof is the status check: every read answers 200. A deadlocked server cannot do that,
because the reads caught in it fail when the connection pool times out. The elapsed time is
only a second, coarse check and not the proof.
"""

import threading
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from hms.config import Settings
from hms.main import create_app
from tests.conftest import (
    DEFAULT_HEADERS,
    LocalKeyVerifier,
    register_patient,
    reset_database,
)

THREADS, CONNECTIONS = 4, 2
# Far longer than the burst takes on a slow machine. The proof of no deadlock is the status
# check: every read answers 200, which a request that waited this long for a connection
# would not.
POOL_TIMEOUT_SECONDS = 60.0
BURST = 20


@pytest.fixture
def tiny_server(postgres_url: str | None) -> Iterator[tuple[str, str]]:
    if not postgres_url:
        pytest.skip("needs PostgreSQL: the audit chain lock only exists there")
    settings = Settings(
        database_url=postgres_url,
        db_pool_size=CONNECTIONS,
        db_max_overflow=0,
        db_pool_timeout_seconds=POOL_TIMEOUT_SECONDS,
        threadpool_size=THREADS,
    )
    app = create_app(settings, LocalKeyVerifier())
    reset_database(app)
    with TestClient(app, headers=DEFAULT_HEADERS) as setup:
        patient_id = register_patient(setup)["id"]

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", patient_id
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        app.state.db.engine.dispose()


def test_burst_of_audited_reads_does_not_deadlock_the_pools(tiny_server):
    base_url, patient_id = tiny_server

    def view_record(_: int) -> int | str:
        try:
            url = f"{base_url}/patients/{patient_id}"
            return httpx.get(
                url, headers=DEFAULT_HEADERS, timeout=2 * POOL_TIMEOUT_SECONDS
            ).status_code
        except httpx.HTTPError as exc:
            return type(exc).__name__

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=BURST) as pool:
        statuses = Counter(pool.map(view_record, range(BURST)))
    elapsed = time.perf_counter() - started

    assert statuses == {200: BURST}
    # Before the fix, progress came only from connection-pool timeouts.
    assert elapsed < POOL_TIMEOUT_SECONDS


def test_every_module_router_commits_before_serialising():
    """A new module that forgets TransactionalRoute would reintroduce the deadlock."""
    import importlib
    import pkgutil

    import hms.modules
    from hms.shared.routing import TransactionalRoute

    routers = {
        info.name: importlib.import_module(f"hms.modules.{info.name}.api").router
        for info in pkgutil.iter_modules(hms.modules.__path__)
    }
    assert routers, "no module routers found"
    assert {name: r.route_class for name, r in routers.items()} == dict.fromkeys(
        routers, TransactionalRoute
    )


def test_busy_audit_log_fails_fast_with_503_and_changes_nothing(postgres_url):
    if not postgres_url:
        pytest.skip("needs PostgreSQL: the audit chain lock only exists there")
    from sqlalchemy import text

    from hms.modules.audit.service import AUDIT_CHAIN_LOCK_KEY

    app = create_app(
        Settings(database_url=postgres_url, audit_lock_timeout_ms=300), LocalKeyVerifier()
    )
    reset_database(app)
    with TestClient(app, headers=DEFAULT_HEADERS) as client:
        # Another transaction holds the audit chain lock and doesn't let go.
        with app.state.db.engine.connect() as blocker, blocker.begin():
            blocker.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": AUDIT_CHAIN_LOCK_KEY})
            started = time.perf_counter()
            response = client.post(
                "/patients",
                json={
                    "given_name": "Busy",
                    "family_name": "Log",
                    "birth_date": "1980-01-01",
                    "gender": "female",
                },
            )
            elapsed = time.perf_counter() - started

        assert response.status_code == 503
        assert response.headers["Retry-After"] == "1"
        assert elapsed < 2
        # No audit entry means no action: the registration was rolled back with it.
        assert client.get("/patients", params={"q": "Busy"}).json() == []
    app.state.db.engine.dispose()
