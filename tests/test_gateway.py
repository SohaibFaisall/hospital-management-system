"""`docker/gateway/ms.conf`: every public route reaches its own service, and nothing else does.

The test reads the configuration and picks a location the way nginx does. That the running
gateway agrees (and refuses encoded ways to /internal) is checked on the stack itself.
"""

import importlib
import re
from pathlib import Path

import pytest

from hms.config import Settings
from hms.services.app import SERVICES

GATEWAY_DIR = Path(__file__).resolve().parents[1] / "docker" / "gateway"
CONF = (GATEWAY_DIR / "ms.conf").read_text()

# `location [modifier] pattern {`, followed by its body up to the matching brace.
LOCATION = re.compile(
    r"^\s*location\s+(?:(=|\^~|~\*|~)\s+)?(\S+)\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.M
)


def location_for(path: str) -> str:
    """The body of the location nginx would choose: exact, then the longest prefix (final if
    `^~`), then the first matching regular expression, then that prefix."""
    locations = LOCATION.findall(CONF)
    for modifier, pattern, body in locations:
        if modifier == "=" and path == pattern:
            return body
    prefixes = [x for x in locations if x[0] in ("", "^~") and path.startswith(x[1])]
    best = max(prefixes, key=lambda x: len(x[1]), default=None)
    if best and best[0] == "^~":
        return best[2]
    for modifier, pattern, body in locations:
        flags = re.I if modifier == "~*" else 0
        if modifier in ("~", "~*") and re.search(pattern, path, flags):
            return body
    assert best, f"no location for {path}"
    return best[2]


def destination(path: str) -> str | int:
    """The service a path is proxied to, or the status the gateway answers itself."""
    body = location_for(path)
    upstream = re.search(r"set \$upstream http://([\w-]+):8000;", body)
    if upstream:
        assert "proxy_pass $upstream;" in body, path
        return upstream.group(1)
    return int(re.search(r"return (\d{3})", body).group(1))


def public_paths() -> list[tuple[str, str]]:
    found = []
    for name in SERVICES:
        module = importlib.import_module(f"hms.services.{name}")
        settings = Settings(database_url="sqlite://", auto_create_schema=True)
        paths = module.create_app(settings, run_relay=False).openapi()["paths"]
        found += [(name, re.sub(r"\{\w+\}", "abc-123", p)) for p in paths if p != "/health"]
    return found


@pytest.mark.parametrize(("service", "path"), public_paths())
def test_every_public_route_reaches_its_service(service, path):
    assert destination(path) == service


@pytest.mark.parametrize(
    "path",
    [
        "/internal",
        "/internal/",
        "/internal/patients/x/exists",
        "/internal/practitioners/x/exists",
        "/INTERNAL/patients/x/exists",
        "/Internal",
    ],
)
def test_internal_routes_are_not_exposed(path):
    assert destination(path) == 404


@pytest.mark.parametrize(
    "path", ["/", "/docs", "/openapi.json", "/patientsx", "/health/", "/health/billing-worker"]
)
def test_an_unknown_path_is_not_found(path):
    assert destination(path) == 404


# The raw-path guard: nginx picks a location by the normalised path, but the service receives
# the path as the client sent it, so these spellings must never get as far as a location.
GUARD = re.compile(
    r'^    if \(\$request_uri (~\*?) "([^"]*)"\) \{\s*return (\d{3})[^{}]*(?:\{[^{}]*\})?[^{}]*\}',
    re.M,
)


def guard_status(request_uri: str) -> int | None:
    """What the server-level guard answers itself, or None if the request goes on."""
    guards = GUARD.findall(CONF)  # indented once: at server level, before any location
    assert guards, "the gateway has no raw-path guard on $request_uri"
    for operator, pattern, status in guards:
        if re.search(pattern, request_uri, re.I if operator == "~*" else 0):
            return int(status)
    return None


@pytest.mark.parametrize(
    "request_uri",
    [
        "/patients/../internal/patients/x/exists",
        "/patients/./x",
        "/patients/%2e%2e/internal/patients/x/exists",
        "/patients/%2E%2E/internal",
        "/patients/.%2e/internal",
        "/patients/%2E./internal",
        "/patients/%2e/x",
        "/patients/..",
        "/patients/.?q=a",
        "/patients%2f..%2finternal",
        "/patients%2F..%2Finternal",
        "/patients/x%2F",
        "/patients#/../internal",
        "/patients%23/x",
    ],
)
def test_a_path_that_nginx_and_the_service_could_read_differently_is_refused(request_uri):
    assert guard_status(request_uri) == 404


@pytest.mark.parametrize(
    "request_uri",
    [
        "/patients",
        "/patients/abc-123/fhir",
        "/patients/.hidden",
        "/patients/...",
        "/patients?q=..",
        "/patients?q=a%2Fb",
        "/patients?q=%23",
        "/audit?subject_id=a/../b",
    ],
)
def test_an_ordinary_path_and_any_query_pass_the_guard(request_uri):
    assert guard_status(request_uri) is None


@pytest.mark.parametrize("conf", ["m.conf", "ms.conf"])
def test_both_gateways_give_up_on_connecting_after_the_same_time(conf):
    """So that the versions behave alike under overload."""
    text = (GATEWAY_DIR / conf).read_text()

    assert re.findall(r"^\s*proxy_connect_timeout (\S+);", text, re.M) == ["5s"]


@pytest.mark.parametrize("name", SERVICES)
def test_each_services_health_can_be_asked_through_the_gateway(name):
    path = f"/health/{name}"

    assert destination(path) == name
    assert "rewrite ^ /health break;" in location_for(path)


def test_health_is_the_gateway_itself_and_says_so():
    assert destination("/health") == 200
    assert '"scope":"gateway"' in location_for("/health")


def test_upstream_names_are_resolved_per_request():
    """So a stopped service neither stops nginx starting nor breaks the other routes."""
    assert "resolver 127.0.0.11" in CONF
    assert re.findall(r"proxy_pass (\S+);", CONF) == ["$upstream"] * CONF.count("proxy_pass ")
    assert not re.search(r"^\s*upstream\s", CONF, re.M)


@pytest.mark.parametrize("directive", ["proxy_read_timeout", "proxy_send_timeout"])
def test_the_gateway_waits_longer_than_a_service_takes_to_answer_503(directive):
    # The slowest of the services' own limits is the database pool's.
    seconds = int(re.search(rf"{directive} (\d+)s;", CONF).group(1))
    assert seconds > Settings().db_pool_timeout_seconds
