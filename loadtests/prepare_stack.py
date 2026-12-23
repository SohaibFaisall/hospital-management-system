"""Recreate a version's databases, migrate them and load the Synthea data.

    python loadtests/prepare_stack.py --version m-sync

Only the databases of the chosen version are dropped and recreated; `hms`, `hms_test` and
`postgres` are never touched. The compose stack for the version must have been built and
started once (`docker compose --profile m-sync up -d --build`). Data is imported by running
the importer inside the application container, where the Synthea folder is mounted read-only
at /synthea.

For `ms`, patients are imported in the `patients` container and practitioners in the
`scheduling` one, each into its own database. The script then waits until every event in
every service's outbox has its audit entry, and sends each service one signed request, so
that it has fetched Keycloak's signing keys before anything is measured.

In order: the Synthea folder is checked, so that nothing is reset without patients to load;
every version's application services and gateways are stopped, so nothing publishes
or consumes and two monoliths never both answer to `monolith`; `db` is started if it is not
running; a version that needs the broker starts it and checks that it accepts today's queue
arguments, before anything is dropped; the databases are recreated; the broker's queues are
emptied, because messages outlive the database they were written from; the schema is
migrated; this version's services are started; the data is imported, which must load at least
one patient; and, with background audit, the script waits until every outbox event has its
audit entry.

A version maps to its databases, its services, its migration step and its import step, so
adding a version means adding one entry to VERSIONS.
"""

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pika
import stack
from pika.exceptions import AMQPError, ChannelClosedByBroker

from hms.services.app import SERVICES
from hms.shared import topology

REPO = Path(__file__).resolve().parent.parent
PROTECTED_DATABASES = frozenset({"hms", "hms_test", "postgres", "template0", "template1"})
SYNTHEA_MOUNT = "/synthea"
DB_ADMIN = ["db", "psql", "-U", "hms", "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-q", "-At"]
BROKER_URL = "amqp://hms:hms_local_dev@127.0.0.1:5672/"  # compose.yaml's local broker
# The application services of every version, and the profiles they are in.
MS_WORKERS = ("billing-worker", "ms-audit-worker")
APP_SERVICES = (
    *("monolith", "monolith-async", "audit-worker"),
    *(*SERVICES, *MS_WORKERS),
    *("gateway", "ms-gateway"),  # they share port 8100
)
APP_PROFILES = ("--profile", "m-sync", "--profile", "m-async", "--profile", "ms")
BROKER_QUEUES = (
    *(name for queue in topology.QUEUES for name in (queue.name, queue.dead_name)),
    topology.UNROUTED_QUEUE,
)
# The longest call is the import, about 4 minutes: only a hang reaches this.
COMPOSE_TIMEOUT_SECONDS = 1200.0
SETTLE_TIMEOUT_SECONDS = 1800.0
SETTLE_POLL_SECONDS = 5.0
HEALTH_TIMEOUT_SECONDS = 120.0
GATEWAY = "http://127.0.0.1:8100"
TOKEN_URL = "http://127.0.0.1:8080/realms/hms/protocol/openid-connect/token"
DEMO_PASSWORD = "hms-demo"  # the synthetic demo users of docker/keycloak/hms-realm.json
# One read per service, none of which is audited: (demo user, path).
WARM_UP = (
    ("nurse.joy", "/patients?q=warm-up&limit=1"),
    ("nurse.joy", "/practitioners"),
    ("nurse.joy", "/wards"),
    ("billing.bea", "/billing/accounts?limit=1"),
    ("auditor.ana", "/audit?limit=1"),
)
WARM_UP_TIMEOUT_SECONDS = 60.0
WARM_UP_RETRY_SECONDS = 1.0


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
    services: tuple[str, ...]  # started after the reset
    health: tuple[str, ...]  # URLs that all answer 200 once the stack serves requests
    settle: Callable[[], None] | None = None  # waits for background work the import started
    needs_broker: bool = False
    warm_up: bool = False  # send every service a signed request before reporting ready


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        result = stack.docker("compose", *args, timeout=COMPOSE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        message = (
            f"docker compose {' '.join(args)} did not finish within "
            f"{COMPOSE_TIMEOUT_SECONDS:.0f} s. Is Docker responding?\n"
            f"{error.stdout or ''}{error.stderr or ''}"
        )
        raise SystemExit(redact(message)) from None
    if check and result.returncode != 0:
        message = f"docker compose {' '.join(args)} failed:\n{result.stdout}{result.stderr}"
        raise SystemExit(redact(message))
    return result


def redact(text: str) -> str:
    """Hide the password of every `scheme://user:password@host` URL in `text`."""
    return re.sub(r"(://[^:/@\s]+:)[^@\s]+@", r"\1***@", text)


def sql(statement: str) -> str:
    return compose("exec", "-T", *DB_ADMIN, "-c", statement).stdout.strip()


def refuse_protected(*databases: Database) -> None:
    for database in databases:
        if database.name in PROTECTED_DATABASES:
            raise SystemExit(f"Refusing to touch protected database {database.name!r}")


def recreate_database(database: Database) -> None:
    refuse_protected(database)
    # FORCE disconnects the running application's pooled connections.
    sql(f'DROP DATABASE IF EXISTS "{database.name}" WITH (FORCE)')
    sql(f'CREATE DATABASE "{database.name}" OWNER "{database.owner}"')
    sql(f'REVOKE CONNECT ON DATABASE "{database.name}" FROM PUBLIC')


def stop_app_services() -> None:
    compose(*APP_PROFILES, "stop", *APP_SERVICES)


def broker_is_running() -> bool:
    result = compose("--profile", "broker", "ps", "--status", "running", "-q", "rabbitmq")
    return bool(result.stdout.strip())


class OldTopology(Exception):
    """The broker holds a queue or exchange declared with other arguments."""


def with_broker(action: Callable[[pika.adapters.blocking_connection.BlockingChannel], None]):
    """Run `action` on a channel to a broker that has the whole topology declared."""
    connection = pika.BlockingConnection(pika.URLParameters(BROKER_URL))
    try:
        channel = connection.channel()
        try:
            topology.declare(channel)  # a new broker has no queues yet
        except ChannelClosedByBroker as error:
            if error.reply_code != 406:  # PRECONDITION_FAILED
                raise
            raise OldTopology(
                f"The broker holds an older topology (406 {error.reply_text}). "
                "See the one-time step in src/hms/shared/topology.py."
            ) from error
        action(channel)
    finally:
        connection.close()


def check_broker_topology() -> None:
    try:
        with_broker(lambda channel: None)
    except OldTopology as error:
        raise SystemExit(str(error)) from None


def purge_broker_queues() -> None:
    # Over AMQP, not `rabbitmqctl`: that starts a second Erlang VM inside the broker's
    # 0.3 CPU and takes about a minute per call.
    def purge(channel: pika.adapters.blocking_connection.BlockingChannel) -> None:
        for queue in BROKER_QUEUES:
            channel.queue_purge(queue)

    with_broker(purge)


def exec_in(service: str, *command: str) -> str:
    return compose("exec", "-T", service, *command).stdout


def migrate_in(profile: str, service: str) -> Callable[[], None]:
    def migrate() -> None:
        # A one-off container: the service itself starts only once its schema exists.
        compose(
            "--profile", profile, "run", "--rm", "--no-deps", "-T", service,
            "alembic", "upgrade", "head",
        )  # fmt: skip

    return migrate


def migrate_services() -> None:
    """Each service's database gets its own baseline, run in the service's own container,
    whose HMS_DATABASE_URL names that database and the service's own role."""
    for name in SERVICES:
        compose(
            "--profile", "ms", "run", "--rm", "--no-deps", "-T", name,
            "alembic", "-c", "alembic_services.ini", "-x", f"service={name}", "upgrade", "head",
        )  # fmt: skip


def load_in(service: str) -> Callable[[], str]:
    def load() -> str:
        return exec_in(service, "python", "-m", "hms.tools.synthea_import", SYNTHEA_MOUNT)

    return load


def load_services() -> str:
    """Patients into the Patients database and practitioners into Scheduling's."""
    return "".join(
        exec_in(name, "python", "-m", "hms.tools.synthea_import", "--service", name, SYNTHEA_MOUNT)
        for name in ("patients", "scheduling")
    )


def require_synthea_files(profile: str) -> None:
    """Fail before anything is stopped or dropped. Docker creates a missing folder and mounts
    it empty, so the import would only report that it read no files."""
    config = json.loads(compose("--profile", profile, "config", "--format", "json").stdout)
    mounts = (m for s in config["services"].values() for m in s.get("volumes", ()))
    folders = {Path(m["source"]) for m in mounts if m["target"] == SYNTHEA_MOUNT}
    for folder in folders:
        if not any(folder.glob("*.json")):
            raise SystemExit(
                f"No Synthea patients to load: {folder} has no .json files.\n"
                "Generate them, or set SYNTHEA_DIR to the folder that has them: see "
                "'Load synthetic patients' in README.md. Nothing was changed."
            )


def require_patients(report: str) -> None:
    """A measurement on an empty database would look fast and mean nothing."""
    imported = re.findall(r"^Patients imported:\s+(\d+)", report, re.M)
    if not any(int(count) for count in imported):
        raise SystemExit(
            "The import loaded no patients. Check the report above and the SYNTHEA_DIR folder."
        )


def wait_healthy(url: str, seconds: float = HEALTH_TIMEOUT_SECONDS) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if urllib.request.urlopen(url, timeout=3).status == 200:
                return
        except OSError:
            time.sleep(1)
    raise SystemExit(f"{url} did not become healthy within {seconds:.0f} s")


def demo_token(username: str) -> str:
    form = {
        "grant_type": "password",
        "client_id": "hms-web",
        "username": username,
        "password": DEMO_PASSWORD,
    }
    request = urllib.request.Request(TOKEN_URL, urllib.parse.urlencode(form).encode())
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)["access_token"]


def warm_up_services() -> None:
    """A service fetches Keycloak's signing keys on its first signed request, which may
    fail. Do that now, so that no measurement starts with it."""
    for username, path in WARM_UP:
        headers = {"Authorization": f"Bearer {demo_token(username)}"}
        request = urllib.request.Request(f"{GATEWAY}{path}", headers=headers)
        deadline = time.monotonic() + WARM_UP_TIMEOUT_SECONDS
        while True:
            try:
                with urllib.request.urlopen(request, timeout=30):
                    break
            except OSError as error:  # HTTPError too: it names the status, not the token
                if time.monotonic() >= deadline:
                    raise SystemExit(f"Warm-up of {path} failed: {error}") from None
                time.sleep(WARM_UP_RETRY_SECONDS)
        print(f"    warmed up {path.split('?')[0]}", flush=True)


def wait_for_audit_to_catch_up(database: str) -> None:
    """M-async: the import wrote its events to the outbox. Wait until each one has its audit
    entry, so a load test starts with no backlog. Totals would not do: an entry without an
    outbox row would hide an event that is still missing."""
    query = (
        "SELECT count(*) FROM outbox o WHERE NOT EXISTS "
        "(SELECT 1 FROM audit_log a WHERE a.event_id = o.event_id)"
    )
    deadline = time.monotonic() + SETTLE_TIMEOUT_SECONDS
    while True:
        out = compose("exec", "-T", "db", "psql", "-U", "hms", "-d", database, "-At", "-c", query)
        missing = int(out.stdout.strip())
        print(f"    audit backlog: {missing} events", flush=True)
        if missing == 0:
            return
        if time.monotonic() >= deadline:
            raise SystemExit(
                f"{missing} outbox events still have no audit entry after "
                f"{SETTLE_TIMEOUT_SECONDS:.0f} s. Check `docker compose logs audit-worker` "
                "and the audit.all.dead queue."
            )
        time.sleep(SETTLE_POLL_SECONDS)


def event_ids(database: str, table: str) -> set[str]:
    query = f"SELECT event_id FROM {table}"
    out = compose("exec", "-T", "db", "psql", "-U", "hms", "-d", database, "-At", "-c", query)
    return set(out.stdout.split())


def wait_for_services_audit() -> None:
    """MS: the outboxes and the audit log are in different databases, so compare event ids
    here. Wait until every event of every outbox has its audit entry."""
    deadline = time.monotonic() + SETTLE_TIMEOUT_SECONDS
    while True:
        # Outboxes first: the audit log must have caught up with what they held by then.
        published = {name: event_ids(f"hms_{name}", "outbox") for name in SERVICES}
        audited = event_ids("hms_audit", "audit_log")
        missing = {n: len(ids - audited) for n, ids in published.items() if ids - audited}
        print(
            f"    audit backlog: {sum(missing.values())} of "
            f"{sum(map(len, published.values()))} events",
            flush=True,
        )
        if not missing:
            return
        if time.monotonic() >= deadline:
            listed = ", ".join(f"{name}: {count}" for name, count in missing.items())
            raise SystemExit(
                f"Outbox events still without an audit entry after "
                f"{SETTLE_TIMEOUT_SECONDS:.0f} s ({listed}). Check `docker compose logs` of "
                "ms-audit-worker and of those services, and the audit.all.dead queue."
            )
        time.sleep(SETTLE_POLL_SECONDS)


GATEWAY_HEALTH = (f"{GATEWAY}/health",)
# The gateway's own /health says nothing about the services, so ask each of them.
SERVICES_HEALTH = tuple(f"{GATEWAY}/health/{name}" for name in SERVICES)
MONO = (Database("hms_mono", "hms"),)
VERSIONS: dict[str, Version] = {
    "m-sync": Version(
        "m-sync",
        MONO,
        migrate_in("m-sync", "monolith"),
        load_in("monolith"),
        ("monolith", "gateway"),
        GATEWAY_HEALTH,
    ),
    # The importer's audit events go through the outbox here, so the worker has a backlog to
    # clear while and after the import runs.
    "m-async": Version(
        "m-async",
        MONO,
        migrate_in("m-async", "monolith-async"),
        load_in("monolith-async"),
        ("monolith-async", "audit-worker", "gateway"),
        GATEWAY_HEALTH,
        lambda: wait_for_audit_to_catch_up("hms_mono"),
        needs_broker=True,
    ),
    "ms": Version(
        "ms",
        tuple(Database(f"hms_{s}", f"hms_{s}") for s in SERVICES),
        migrate_services,
        load_services,
        (*SERVICES, *MS_WORKERS, "ms-gateway"),
        SERVICES_HEALTH,
        wait_for_services_audit,
        needs_broker=True,
        warm_up=True,
    ),
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", required=True, choices=sorted(VERSIONS))
    version = VERSIONS[parser.parse_args().version]

    refuse_protected(*version.databases)  # all of them, before anything is stopped

    require_synthea_files(version.profile)

    print("--- stopping the application services", flush=True)
    stop_app_services()
    compose("up", "-d", "--wait", "db")  # the reset runs in it
    if version.needs_broker:
        compose("--profile", version.profile, "up", "-d", "--wait", "rabbitmq")
        check_broker_topology()  # before anything is dropped
    for database in version.databases:
        print(f"--- recreating {database.name}", flush=True)
        recreate_database(database)
    if broker_is_running():
        print("--- emptying the broker's queues", flush=True)
        try:
            purge_broker_queues()
        except OldTopology as error:  # only M-sync gets here: the others were checked
            print(f"    skipped. {error}", flush=True)
        except AMQPError as error:
            if version.needs_broker:
                raise
            print(f"    skipped, the broker does not answer ({type(error).__name__})", flush=True)
    print("--- migrating", flush=True)
    version.migrate()
    print(f"--- starting {', '.join(version.services)}", flush=True)
    compose("--profile", version.profile, "up", "-d", *version.services)
    for url in version.health:
        wait_healthy(url)
    print("--- importing Synthea (about 4 minutes)", flush=True)
    report = version.load()
    print(report, flush=True)
    require_patients(report)
    if version.settle:
        print("--- waiting for the background audit to catch up", flush=True)
        version.settle()
    if version.warm_up:
        print("--- warming up the services", flush=True)
        warm_up_services()
    print("Ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
