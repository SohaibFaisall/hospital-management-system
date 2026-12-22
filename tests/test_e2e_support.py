"""The parts of the end-to-end suite that need no running stack."""

import httpx
import pytest

from tests.e2e import support

M_SYNC = support.Config("http://127.0.0.1:8100", "m-sync")


def test_without_a_base_url_there_is_no_configuration():
    assert support.configuration({}) is None
    assert support.configuration({"HMS_E2E_VERSION": "ms"}) is None


@pytest.mark.parametrize("version", ["m-sync", "m-async", "ms"])
def test_the_configuration_names_the_stack_and_its_version(version):
    environ = {"HMS_E2E_BASE_URL": "http://127.0.0.1:8100/", "HMS_E2E_VERSION": version}

    assert support.configuration(environ) == support.Config("http://127.0.0.1:8100", version)


@pytest.mark.parametrize("environ", [{}, {"HMS_E2E_VERSION": ""}, {"HMS_E2E_VERSION": "M-SYNC"}])
def test_a_base_url_without_a_known_version_is_an_error(environ):
    with pytest.raises(ValueError, match="HMS_E2E_VERSION must be one of m-sync, m-async, ms"):
        support.configuration({"HMS_E2E_BASE_URL": "http://127.0.0.1:8100"} | environ)


@pytest.mark.parametrize(
    ("version", "running"),
    [
        ("m-sync", {"monolith", "gateway"}),
        ("m-async", {"monolith-async", "audit-worker", "gateway"}),
        (
            "ms",
            {"patients", "scheduling", "admissions", "billing", "audit"}
            | {"billing-worker", "ms-audit-worker", "ms-gateway"},
        ),
    ],
)
def test_only_the_named_versions_services_count_as_running_it(version, running):
    config = support.Config("http://127.0.0.1:8100", version)
    infrastructure = {"db", "keycloak", "rabbitmq"}

    assert support.mismatch(config, running | infrastructure, "127.0.0.1:8100") is None

    for other in ("m-sync", "m-async", "ms"):
        if other != version:
            wrong = support.Config(config.base_url, other)
            assert support.mismatch(wrong, running | infrastructure, "127.0.0.1:8100")


def test_a_service_missing_from_the_version_is_a_mismatch():
    assert "monolith" in support.mismatch(M_SYNC, {"gateway"}, "127.0.0.1:8100")


@pytest.mark.parametrize(
    "base_url", ["http://127.0.0.1:8000", "http://example.test:8100", "http://127.0.0.1"]
)
def test_a_base_url_that_is_not_the_stacks_gateway_is_a_mismatch(base_url):
    config = support.Config(base_url, "m-sync")

    message = support.mismatch(config, {"monolith", "gateway"}, "127.0.0.1:8100")

    assert "127.0.0.1:8100" in message


def test_localhost_names_the_same_gateway():
    config = support.Config("http://localhost:8100", "m-sync")

    assert support.mismatch(config, {"monolith", "gateway"}, "127.0.0.1:8100") is None


def test_eventually_returns_the_first_truthy_value():
    values = iter([None, 0, "ready"])

    assert support.eventually(lambda: next(values), interval=0) == "ready"


def test_eventually_retries_a_failing_check():
    attempts = []

    def check():
        attempts.append(1)
        assert len(attempts) == 3
        return True

    assert support.eventually(check, interval=0) is True


def test_eventually_reports_the_last_value_when_it_times_out():
    values = iter(range(1000))

    with pytest.raises(AssertionError, match=r"last value: \[\]"):
        support.eventually(lambda: [], timeout=0.05, interval=0.01)
    with pytest.raises(AssertionError, match="last value: 0"):
        support.eventually(lambda: next(values) and 0, timeout=0, interval=0)


def test_eventually_reports_the_last_error_when_it_times_out():
    def check():
        raise AssertionError("still 1 entry, not 2")

    with pytest.raises(AssertionError, match="still 1 entry, not 2"):
        support.eventually(check, timeout=0.05, interval=0.01)


class FixedTokens:
    def header(self, role):
        return {"Authorization": f"Bearer secret-of-the-{role}"}


def test_requests_carry_the_roles_token_and_never_show_it():
    seen = []

    def answer(request):
        seen.append(request)
        raise httpx.ConnectError("refused", request=request)

    auth = support.DemoAuth("nurse", FixedTokens())
    with (
        httpx.Client(auth=auth, transport=httpx.MockTransport(answer)) as client,
        pytest.raises(httpx.ConnectError) as failed,
    ):
        client.get("http://stack.test/patients")

    assert seen[0].headers["Authorization"] == "Bearer secret-of-the-nurse"
    shown = f"{failed.value!r} {seen[0]!r} {seen[0].headers!r} {auth!r}"
    assert "secret-of" not in shown


def test_every_ward_is_cleaned_before_the_errors_are_raised():
    cleaned = []

    class Ward:
        def __init__(self, name, error=None):
            self.name, self.error = name, error

        def free_the_beds(self):
            cleaned.append(self.name)
            if self.error:
                raise self.error

    failures = [AssertionError("bed stuck"), httpx.ConnectError("refused")]
    wards = [Ward("a", failures[0]), Ward("b"), Ward("c", failures[1]), Ward("d")]

    with pytest.raises(ExceptionGroup) as raised:
        support.free_every_ward(wards)

    assert cleaned == ["a", "b", "c", "d"]
    assert list(raised.value.exceptions) == failures


@pytest.mark.parametrize("service", ["db", "keycloak", "rabbitmq", "billing", "monolith"])
def test_only_the_named_ms_services_may_be_stopped(monkeypatch, service):
    calls = []
    monkeypatch.setattr(support, "compose", lambda *args: calls.append(args))

    with pytest.raises(ValueError), support.stopped(service, lambda: True):
        pass

    assert calls == []


def test_a_stopped_service_is_started_again_even_when_the_test_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(support, "compose", lambda *args: calls.append(" ".join(args)))

    with pytest.raises(RuntimeError), support.stopped("patients", lambda: calls.append("healthy")):
        calls.append("test body")
        raise RuntimeError("the assertion failed")

    assert calls == [
        "--profile ms stop patients",
        "test body",
        "--profile ms start patients",
        "healthy",
    ]
