"""The running Docker stack, as the measurement tools and the end-to-end suite see it.

Which version is up, what its containers are built from and limited to, and read access to
its databases. Local development credentials only (compose.yaml).
"""

import json
import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg

REPO = Path(__file__).resolve().parent.parent
DOCKER_DESKTOP_BIN = Path("C:/Program Files/Docker/Docker/resources/bin")

VERSIONS = ("m-sync", "m-async", "ms")
GATEWAY_ADDRESS = "127.0.0.1:8100"  # compose.yaml: the gateway of every version
SERVICES = ("patients", "scheduling", "admissions", "billing", "audit")
GATEWAYS = ("gateway", "ms-gateway")
# Well over the 30 s stop grace period and the slowest normal call: only a hang reaches it.
COMPOSE_TIMEOUT_SECONDS = 120.0
# The application containers that run in each version, and no others.
APP_SERVICES = {
    "m-sync": {"monolith", "gateway"},
    "m-async": {"monolith-async", "audit-worker", "gateway"},
    "ms": {*SERVICES, "billing-worker", "ms-audit-worker", "ms-gateway"},
}
DATABASE_LOGIN = {
    "host": "127.0.0.1",
    "port": 5433,
    "user": "hms",
    "password": "hms_local_dev",
}


class StackError(RuntimeError):
    pass


# --- Docker ------------------------------------------------------------------------------


def docker_executable() -> str:
    found = shutil.which("docker")
    if found:
        return found
    fallback = DOCKER_DESKTOP_BIN / "docker.exe"
    return str(fallback) if fallback.exists() else "docker"


def docker(*args: str, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """Run docker in its own process group, so that Ctrl+C reaches only the Python process,
    which then decides what still has to run (starting a stopped service again)."""
    return subprocess.run(
        [docker_executable(), *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=timeout,
        env={**os.environ, "PATH": f"{DOCKER_DESKTOP_BIN}{os.pathsep}{os.environ['PATH']}"},
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        start_new_session=os.name == "posix",
    )


def compose(*args: str) -> str:
    try:
        result = docker("compose", *args, timeout=COMPOSE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise StackError(
            f"docker compose {' '.join(args)} did not finish within "
            f"{COMPOSE_TIMEOUT_SECONDS:.0f} s. Is Docker responding?"
        ) from error
    if result.returncode != 0:
        raise StackError(f"docker compose {' '.join(args)} failed:\n{result.stderr}")
    return result.stdout


def running_services() -> set[str]:
    listing = compose("ps", "--status", "running", "--format", "json")
    return {json.loads(line)["Service"] for line in listing.splitlines() if line}


def project_container_ids() -> list[str]:
    """This Compose project's running containers."""
    return compose("ps", "-q").split()


# --- which version is up -----------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    base_url: str
    version: str


def mismatch(
    config: Config,
    running: set[str],
    gateway: str = GATEWAY_ADDRESS,
    *,
    url_name: str = "HMS_E2E_BASE_URL",
    version_name: str = "HMS_E2E_VERSION",
) -> str | None:
    """Why the running stack is not the version named, or None if it is."""
    url = urlsplit(config.base_url)
    address = f"{url.hostname}:{url.port}".replace("localhost:", "127.0.0.1:")
    if address != gateway:
        return f"{url_name} is {config.base_url}, but the stack's gateway is at {gateway}"
    application = set().union(*APP_SERVICES.values()) & running
    expected = APP_SERVICES[config.version]
    if application != expected:
        return (
            f"{version_name} is {config.version}, which runs {sorted(expected)}, "
            f"but the application containers running are {sorted(application)}"
        )
    return None


# --- what is being measured --------------------------------------------------------------


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True, cwd=REPO, check=False)
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def git_commit() -> str:
    return git("rev-parse", "--short", "HEAD") or "unknown"


def clean_tree() -> bool:
    """Nothing uncommitted, apart from earlier results."""
    return git("status", "--porcelain", "--", ".", ":(exclude)loadtests/results") == ""


def container_record(inspected: Mapping[str, Any]) -> dict[str, Any]:
    """One container of `docker inspect`: what it runs and what it may use (0: no limit)."""
    host = inspected["HostConfig"]
    return {
        "service": inspected["Config"]["Labels"]["com.docker.compose.service"],
        "image": inspected["Config"]["Image"],
        "image_id": inspected["Image"],
        "cpus": host["NanoCpus"] / 1e9,
        "memory_mb": host["Memory"] / 2**20,
    }


def _docker_output(*args: str) -> str:
    result = docker(*args)
    if result.returncode != 0:
        raise StackError(f"docker {' '.join(args[:2])} failed:\n{result.stderr}")
    return result.stdout.strip()


def stack_info(version: str) -> dict[str, Any]:
    """The commit, the images and every running container's limits, for the results."""
    inspected = json.loads(_docker_output("inspect", *project_container_ids()))
    containers = sorted(map(container_record, inspected), key=lambda c: c["service"])
    application = APP_SERVICES[version] - set(GATEWAYS)
    image_ids = sorted({c["image_id"] for c in containers if c["service"] in application})
    current = _docker_output("image", "inspect", "hms:dev", "--format", "{{.Id}}")
    return {
        "version": version,
        "commit": git_commit(),
        "clean_tree": clean_tree(),
        "image_ids": image_ids,
        "image_created": [
            _docker_output("image", "inspect", image, "--format", "{{.Created}}")
            for image in image_ids
        ],
        "image_is_current_build": image_ids == [current],
        "containers": containers,
    }


def warn_if_not_a_commit(info: Mapping[str, Any]) -> None:
    if not info["image_is_current_build"] or not info["clean_tree"]:
        print(
            "WARNING: the images are not the current `hms:dev` build, or the working tree "
            "has uncommitted changes. These results are not those of a commit.",
            flush=True,
        )


def describe_stack(info: Mapping[str, Any]) -> list[str]:
    """The Markdown both reports open with."""
    images = ", ".join(f"`{i}`" for i in info["image_ids"])
    stale = "" if info["image_is_current_build"] else " (NOT the current `hms:dev` build)"
    tree = "was clean" if info["clean_tree"] else "had uncommitted changes"
    lines = [
        f"- Version: `{info['version']}`",
        f"- Commit `{info['commit']}`; the working tree {tree}",
        f"- Image: {images}{stale}",
        "",
        "| Container | CPUs | Memory MB |",
        "|---|---:|---:|",
    ]
    lines += [
        f"| `{c['service']}` | {c['cpus']:g} | {c['memory_mb']:.0f} |" for c in info["containers"]
    ]
    return lines


# --- the databases -----------------------------------------------------------------------


@dataclass(frozen=True)
class Databases:
    """Where a version keeps what the measurements read."""

    outbox: tuple[str, ...]  # M-sync writes no outbox: its audit entry is in the request
    audit: str
    billing: str
    admissions: str
    billing_from_broker: bool  # billing handles admissions after the response


def databases(version: str) -> Databases:
    if version == "ms":
        return Databases(
            tuple(f"hms_{name}" for name in SERVICES),
            "hms_audit",
            "hms_billing",
            "hms_admissions",
            True,
        )
    outbox = ("hms_mono",) if version == "m-async" else ()
    return Databases(outbox, "hms_mono", "hms_mono", "hms_mono", False)


class Postgres:
    """One autocommit connection per database, for one thread. `query(database, sql, params)`."""

    def __init__(self) -> None:
        self._connections: dict[str, psycopg.Connection] = {}

    def __call__(self, database: str, sql: str, params: Sequence[Any] = ()) -> list[tuple]:
        connection = self._connections.get(database)
        if connection is None or connection.closed:
            connection = psycopg.connect(
                dbname=database,
                autocommit=True,
                connect_timeout=5,
                options="-c statement_timeout=60000",
                **DATABASE_LOGIN,
            )
            self._connections[database] = connection
        try:
            return connection.execute(sql, params or None).fetchall()
        except psycopg.OperationalError:
            connection.close()
            raise

    def now(self, database: str = "postgres") -> datetime:
        """PostgreSQL's clock, naive UTC: the containers' clock, not the host's."""
        return self(database, "SELECT clock_timestamp() AT TIME ZONE 'UTC'")[0][0]

    def close(self) -> None:
        for connection in self._connections.values():
            connection.close()
        self._connections.clear()


def psql(database: str, sql: str) -> str:
    return compose("exec", "-T", "db", "psql", "-U", "hms", "-d", database, "-At", "-c", sql)
