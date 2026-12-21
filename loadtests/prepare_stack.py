"""Recreate a version's databases, migrate them and load the Synthea data.

    python loadtests/prepare_stack.py --version m-sync

Only the databases of the chosen version are dropped and recreated; `hms`, `hms_test` and
`postgres` are never touched. The compose stack for the version must already be running
(`docker compose --profile m-sync up -d --build`). Data is imported by running the importer
inside the application container, where the Synthea folder is mounted read-only at /synthea.

A version maps to its databases, its migration step and its import step, so adding a
version means adding one entry to VERSIONS.
"""

import argparse
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

REPO = Path(__file__).resolve().parent.parent
PROTECTED_DATABASES = frozenset({"hms", "hms_test", "postgres", "template0", "template1"})
SYNTHEA_MOUNT = "/synthea"
DB_ADMIN = ["db", "psql", "-U", "hms", "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-q", "-At"]


@dataclass(frozen=True)
class Database:
    name: str
    owner: str


@dataclass(frozen=True)
class Version:
    profile: str
    databases: tuple[Database, ...]
    migrate: Callable[[], None]
    load: Callable[[], str]  # returns the importer's report
    restart: tuple[str, ...]  # services whose pooled connections died with the dropped databases
    gateway_health: str  # URL that answers 200 once the stack serves requests
    settle: Callable[[], None] | None = None  # waits for background work the import started


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["docker", "compose", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if check and result.returncode != 0:
        raise SystemExit(f"docker compose {' '.join(args)} failed:\n{result.stdout}{result.stderr}")
    return result


def sql(statement: str) -> str:
    return compose("exec", "-T", *DB_ADMIN, "-c", statement).stdout.strip()


def recreate_database(database: Database) -> None:
    if database.name in PROTECTED_DATABASES:
        raise SystemExit(f"Refusing to touch protected database {database.name!r}")
    # FORCE disconnects the running application's pooled connections.
    sql(f'DROP DATABASE IF EXISTS "{database.name}" WITH (FORCE)')
    sql(f'CREATE DATABASE "{database.name}" OWNER "{database.owner}"')
    sql(f'REVOKE CONNECT ON DATABASE "{database.name}" FROM PUBLIC')


def exec_in(service: str, *command: str) -> str:
    return compose("exec", "-T", service, *command).stdout


def migrate_in(service: str) -> Callable[[], None]:
    def migrate() -> None:
        exec_in(service, "alembic", "upgrade", "head")

    return migrate


def load_in(service: str) -> Callable[[], str]:
    def load() -> str:
        return exec_in(service, "python", "-m", "hms.tools.synthea_import", SYNTHEA_MOUNT)

    return load


def wait_healthy(url: str, seconds: int = 60) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if urllib.request.urlopen(url, timeout=3).status == 200:
                return
        except OSError:
            time.sleep(1)
    raise SystemExit(f"{url} did not become healthy within {seconds} s")


def wait_for_audit_to_catch_up(database: str, seconds: int = 1800) -> None:
    """M-async: the import wrote its events to the outbox; wait until the worker has chained
    them all, so a load test starts with no audit backlog."""
    query = "SELECT (SELECT count(*) FROM outbox), (SELECT count(*) FROM audit_log)"
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        out = compose("exec", "-T", "db", "psql", "-U", "hms", "-d", database, "-At", "-c", query)
        queued, recorded = (int(n) for n in out.stdout.strip().split("|"))
        print(f"    audit backlog: {queued - recorded} of {queued} events", flush=True)
        if recorded >= queued:
            return
        time.sleep(5)
    raise SystemExit(f"The audit worker did not catch up within {seconds} s")


def not_yet(version: str) -> Callable[[], NoReturn]:
    def step() -> NoReturn:
        raise SystemExit(f"Version {version} is not wired up yet (Tasks 6 and 9-10 add it)")

    return step


GATEWAY_HEALTH = "http://127.0.0.1:8100/health"
MONO = (Database("hms_mono", "hms"),)
VERSIONS: dict[str, Version] = {
    "m-sync": Version(
        "m-sync", MONO, migrate_in("monolith"), load_in("monolith"), ("monolith",), GATEWAY_HEALTH
    ),
    # The importer's audit events go through the outbox here, so the worker has a backlog to
    # clear after the import. Both services hold pooled connections to the recreated database.
    "m-async": Version(
        "m-async",
        MONO,
        migrate_in("monolith-async"),
        load_in("monolith-async"),
        ("monolith-async", "audit-worker"),
        GATEWAY_HEALTH,
        lambda: wait_for_audit_to_catch_up("hms_mono"),
    ),
    "ms": Version(
        "ms",
        tuple(
            Database(f"hms_{s}", f"hms_{s}")
            for s in ("patients", "scheduling", "admissions", "billing", "audit")
        ),
        not_yet("ms"),
        not_yet("ms"),
        (),
        GATEWAY_HEALTH,
    ),
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", required=True, choices=sorted(VERSIONS))
    version = VERSIONS[parser.parse_args().version]

    for database in version.databases:
        print(f"--- recreating {database.name}", flush=True)
        recreate_database(database)
    print("--- migrating", flush=True)
    version.migrate()
    print("--- importing Synthea (about 2 minutes)", flush=True)
    print(version.load(), flush=True)
    # The application's pooled connections died with the dropped database.
    if version.restart:
        compose("restart", *version.restart)
    wait_healthy(version.gateway_health)
    if version.settle:
        print("--- waiting for the background audit to catch up", flush=True)
        version.settle()
    print("Ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
