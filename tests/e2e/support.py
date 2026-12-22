"""What the end-to-end tests share: the configuration, clients that act as the demo users,
waiting for what happens in the background, and stopping one of the services."""

import json
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "loadtests"))

from tokens import TOKENS, Tokens  # noqa: E402

VERSIONS = ("m-sync", "m-async", "ms")
GATEWAY_ADDRESS = "127.0.0.1:8100"  # compose.yaml: the gateway of every version
# The application containers that run in each version, and no others.
APP_SERVICES = {
    "m-sync": {"monolith", "gateway"},
    "m-async": {"monolith-async", "audit-worker", "gateway"},
    "ms": {
        *("patients", "scheduling", "admissions", "billing", "audit"),
        *("billing-worker", "ms-audit-worker", "ms-gateway"),
    },
}
STOPPABLE = ("patients", "billing-worker")  # what the fault tests may stop


@dataclass(frozen=True)
class Config:
    base_url: str
    version: str


def configuration(environ: Mapping[str, str]) -> Config | None:
    """None without HMS_E2E_BASE_URL, in which case the suite is skipped."""
    base_url = environ.get("HMS_E2E_BASE_URL")
    if not base_url:
        return None
    version = environ.get("HMS_E2E_VERSION", "")
    if version not in VERSIONS:
        raise ValueError(f"HMS_E2E_VERSION must be one of {', '.join(VERSIONS)}, not {version!r}")
    return Config(base_url.rstrip("/"), version)


def mismatch(config: Config, running: set[str], gateway: str) -> str | None:
    """Why the running stack is not the version under test, or None if it is."""
    url = urlsplit(config.base_url)
    address = f"{url.hostname}:{url.port}".replace("localhost:", "127.0.0.1:")
    if address != gateway:
        return f"HMS_E2E_BASE_URL is {config.base_url}, but the stack's gateway is at {gateway}"
    application = set().union(*APP_SERVICES.values()) & running
    expected = APP_SERVICES[config.version]
    if application != expected:
        return (
            f"HMS_E2E_VERSION is {config.version}, which runs {sorted(expected)}, "
            f"but the application containers running are {sorted(application)}"
        )
    return None


def eventually(fn: Callable[[], Any], timeout: float = 5.0, interval: float = 0.1) -> Any:
    """Call `fn` until it returns something truthy without raising an AssertionError or an
    HTTP error. On time-out, fail with the last value or error."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = fn()
            if value:
                return value
            last = f"last value: {value!r}"
        except (AssertionError, httpx.HTTPError) as error:
            last = f"last error: {type(error).__name__}: {error}"
        if time.monotonic() >= deadline:
            raise AssertionError(f"Not true within {timeout} s; {last}")
        time.sleep(interval)


class DemoAuth(httpx.Auth):
    """Signs each request as the demo user of a role, with a token that is still valid."""

    def __init__(self, role: str, tokens: Tokens = TOKENS) -> None:
        self.role = role
        self.tokens = tokens

    def auth_flow(self, request: httpx.Request) -> Iterator[httpx.Request]:
        request.headers.update(self.tokens.header(self.role))  # httpx hides it in repr()
        yield request


def compose(*args: str) -> str:
    result = subprocess.run(
        ["docker", "compose", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, f"docker compose {' '.join(args)} failed:\n{result.stderr}"
    return result.stdout


def running_services() -> set[str]:
    listing = compose("ps", "--status", "running", "--format", "json")
    return {json.loads(line)["Service"] for line in listing.splitlines() if line}


def free_every_ward(wards: Iterable[Any]) -> None:
    """Free the beds of every ward, even if one of them fails, then raise what failed."""
    errors = []
    for ward in wards:
        try:
            ward.free_the_beds()
        except Exception as error:  # an AssertionError or HTTP error of one ward
            errors.append(error)
    if errors:
        raise ExceptionGroup("Some wards were not cleaned up", errors)


@contextmanager
def stopped(service: str, wait_healthy: Callable[[], Any]) -> Iterator[None]:
    """Stop one of the microservices for the block, then start it and wait for it, however
    the block ends."""
    if service not in STOPPABLE:
        raise ValueError(f"The tests only stop {STOPPABLE}, not {service!r}")
    try:
        compose("--profile", "ms", "stop", service)
        yield
    finally:
        compose("--profile", "ms", "start", service)
        wait_healthy()
