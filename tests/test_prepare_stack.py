"""`loadtests/prepare_stack.py`: the order in which a stack is reset, with Docker faked."""

import io
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pika
import pytest
from pika.exceptions import AMQPConnectionError, ChannelClosedByBroker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

import prepare_stack  # noqa: E402

QUEUES = [
    "audit.all",
    "audit.all.dead",
    "billing.admissions",
    "billing.admissions.dead",
    "hms.unrouted",
]


class FakeCompose:
    """Records every `docker compose` call and answers the ones that are read."""

    synthea_dir: Path  # what SYNTHEA_DIR resolves to; set for every test by `synthea_dir`

    def __init__(
        self,
        *,
        broker_running: bool,
        unrecorded: int = 0,
        outboxes: dict[str, list[str]] | None = None,  # database -> event ids
        audited: list[list[str]] | None = None,  # what the audit log holds, poll by poll
        patients: int = 1000,  # how many the Synthea folder gives the patients' importer
    ) -> None:
        self.patients = patients
        self.broker_running = broker_running
        self.unrecorded = unrecorded
        self.outboxes = outboxes or {}
        self.audited = list(audited or [[]])
        self.calls: list[str] = []

    def __call__(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        call = " ".join(args)
        self.calls.append(call)
        out = ""
        if "config --format json" in call:
            mount = {"type": "bind", "source": str(self.synthea_dir), "target": "/synthea"}
            services = {"db": {}, "app": {"volumes": [mount]}}
            out = json.dumps({"services": services})
        elif "ps --status running -q rabbitmq" in call:
            out = "abc123\n" if self.broker_running else ""
        elif "NOT EXISTS" in call:
            out = f"{self.unrecorded}\n"
        elif "SELECT event_id FROM outbox" in call:
            out = "".join(f"{i}\n" for i in self.outboxes.get(args[args.index("-d") + 1], []))
        elif "SELECT event_id FROM audit_log" in call:
            assert args[args.index("-d") + 1] == "hms_audit"
            ids = self.audited.pop(0) if len(self.audited) > 1 else self.audited[0]
            out = "".join(f"{i}\n" for i in ids)
        elif "hms.tools.synthea_import" in call:
            # The scheduling service imports practitioners only, so it always reports none.
            found = 0 if "--service scheduling" in call else self.patients
            out = f"Files read:              3\nPatients imported:       {found}\n"
        return subprocess.CompletedProcess(args, 0, out, "")

    def index(self, fragment: str) -> int:
        return next(i for i, call in enumerate(self.calls) if fragment in call)


@pytest.fixture(autouse=True)
def synthea_dir(monkeypatch, tmp_path) -> Path:
    folder = tmp_path / "fhir"
    folder.mkdir()
    (folder / "patient.json").write_text("{}")
    monkeypatch.setattr(FakeCompose, "synthea_dir", folder, raising=False)
    return folder


class FakeBroker:
    """Stands in for pika.BlockingConnection; purges are logged with the compose calls."""

    def __init__(
        self, fake: FakeCompose, *, reachable: bool = True, refusal: Exception | None = None
    ) -> None:
        self.fake = fake
        self.reachable = reachable
        self.refusal = refusal  # what the broker answers to a queue declaration

    def __call__(self, parameters):
        if not self.reachable:
            raise AMQPConnectionError("still booting")
        connection = MagicMock()
        connection.channel.return_value.queue_declare.side_effect = self.refusal
        connection.channel.return_value.queue_purge.side_effect = lambda name: (
            self.fake.calls.append(f"purge {name}")
        )
        return connection


def prepare(
    monkeypatch,
    version: str,
    fake: FakeCompose,
    *,
    reachable: bool = True,
    refusal: Exception | None = None,
) -> int:
    broker = FakeBroker(fake, reachable=reachable, refusal=refusal)
    monkeypatch.setattr(pika, "BlockingConnection", broker)
    monkeypatch.setattr(prepare_stack, "compose", fake)
    monkeypatch.setattr(
        prepare_stack, "wait_healthy", lambda url: fake.calls.append(f"healthy {url}")
    )
    monkeypatch.setattr(prepare_stack, "warm_up_services", lambda: fake.calls.append("warm up"))
    monkeypatch.setattr(sys, "argv", ["prepare_stack.py", "--version", version])
    return prepare_stack.main()


def test_m_async_stops_the_apps_before_resetting_and_starts_them_after(monkeypatch):
    fake = FakeCompose(broker_running=True)

    assert prepare(monkeypatch, "m-async", fake) == 0

    order = [
        fake.index("stop monolith monolith-async audit-worker"),
        fake.index("DROP DATABASE"),
        fake.index("purge audit.all"),
        fake.index("run --rm --no-deps -T monolith-async alembic upgrade head"),
        fake.index("up -d monolith-async audit-worker gateway"),
        fake.index("hms.tools.synthea_import"),
        fake.index("NOT EXISTS"),
    ]
    assert order == sorted(order)
    purged = [call.split()[-1] for call in fake.calls if call.startswith("purge ")]
    assert purged == QUEUES  # only ours, and all of them


def test_m_sync_works_without_a_broker(monkeypatch):
    fake = FakeCompose(broker_running=False)

    assert prepare(monkeypatch, "m-sync", fake) == 0

    assert not [c for c in fake.calls if c.startswith("purge ") or "--wait rabbitmq" in c]
    assert fake.index("stop monolith monolith-async audit-worker") < fake.index("DROP DATABASE")
    assert fake.index("up -d monolith gateway") < fake.index("hms.tools.synthea_import")


def test_m_sync_carries_on_when_the_broker_is_up_but_not_accepting_connections(monkeypatch):
    fake = FakeCompose(broker_running=True)

    assert prepare(monkeypatch, "m-sync", fake, reachable=False) == 0


def test_m_async_does_not_carry_on_when_its_broker_cannot_be_emptied(monkeypatch):
    fake = FakeCompose(broker_running=True)

    with pytest.raises(AMQPConnectionError):
        prepare(monkeypatch, "m-async", fake, reachable=False)

    assert not [c for c in fake.calls if "alembic" in c]


def test_m_async_fails_clearly_when_events_never_get_an_audit_entry(monkeypatch):
    fake = FakeCompose(broker_running=True, unrecorded=3)
    monkeypatch.setattr(prepare_stack, "SETTLE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(prepare_stack, "SETTLE_POLL_SECONDS", 0.01)

    with pytest.raises(SystemExit) as failed:
        prepare(monkeypatch, "m-async", fake)

    assert "3 outbox events still have no audit entry" in str(failed.value)


def test_ms_migrates_each_service_database_as_its_own_role(monkeypatch):
    """Each in its service's own container, whose HMS_DATABASE_URL is that service's database
    and role (tests/test_compose_stacks.py), so no password is on the command line."""
    fake = FakeCompose(broker_running=False)
    monkeypatch.setattr(prepare_stack, "compose", fake)

    prepare_stack.VERSIONS["ms"].migrate()

    assert fake.calls == [
        f"--profile ms run --rm --no-deps -T {name}"
        f" alembic -c alembic_services.ini -x service={name} upgrade head"
        for name in ("patients", "scheduling", "admissions", "billing", "audit")
    ]


OLD_ARGUMENTS = ChannelClosedByBroker(
    406, "PRECONDITION_FAILED - inequivalent arg 'x-dead-letter-exchange' for queue 'audit.all'"
)


@pytest.mark.parametrize("version", ["m-async", "ms"])
def test_an_old_queue_is_reported_before_any_database_is_dropped(monkeypatch, version):
    fake = FakeCompose(broker_running=True)

    with pytest.raises(SystemExit) as failed:
        prepare(monkeypatch, version, fake, refusal=OLD_ARGUMENTS)

    message = str(failed.value)
    assert "src/hms/shared/topology.py" in message
    assert "audit.all" in message and "406" in message
    assert not [c for c in fake.calls if "DROP DATABASE" in c or "alembic" in c]


def test_m_sync_reports_an_old_queue_as_that_and_carries_on(monkeypatch, capsys):
    fake = FakeCompose(broker_running=True)

    assert prepare(monkeypatch, "m-sync", fake, refusal=OLD_ARGUMENTS) == 0

    output = capsys.readouterr().out
    assert "src/hms/shared/topology.py" in output
    assert "does not answer" not in output


@pytest.mark.parametrize("version", ["m-sync", "m-async", "ms"])
def test_an_import_that_loads_no_patients_fails(monkeypatch, capsys, version):
    fake = FakeCompose(broker_running=True, patients=0)

    with pytest.raises(SystemExit, match="no patients"):
        prepare(monkeypatch, version, fake)

    output = capsys.readouterr().out
    assert "Ready." not in output
    assert "Patients imported:       0" in output  # the importer's report still shows why


@pytest.mark.parametrize("version", ["m-sync", "m-async", "ms"])
@pytest.mark.parametrize("missing", ["files", "folder"])
def test_without_synthea_files_nothing_is_stopped_or_dropped(
    monkeypatch, synthea_dir, version, missing
):
    """A first-time user has no patients yet. Docker would mount an empty folder."""
    (synthea_dir / "patient.json").unlink()
    if missing == "folder":
        synthea_dir.rmdir()
    fake = FakeCompose(broker_running=True)

    with pytest.raises(SystemExit) as failed:
        prepare(monkeypatch, version, fake)

    message = str(failed.value)
    assert str(synthea_dir) in message
    assert "SYNTHEA_DIR" in message and "README.md" in message
    assert not [c for c in fake.calls if "config" not in c]


@pytest.mark.parametrize("protected", sorted(prepare_stack.PROTECTED_DATABASES))
def test_a_version_naming_a_protected_database_touches_nothing(monkeypatch, protected):
    fake = FakeCompose(broker_running=True)
    version = replace(
        prepare_stack.VERSIONS["m-sync"],
        databases=(
            prepare_stack.Database("hms_mono", "hms"),
            prepare_stack.Database(protected, "hms"),  # not the first one
        ),
    )
    monkeypatch.setitem(prepare_stack.VERSIONS, "m-sync", version)

    with pytest.raises(SystemExit, match="protected"):
        prepare(monkeypatch, "m-sync", fake)

    assert fake.calls == []


def test_a_failed_command_is_reported_without_database_passwords(monkeypatch):
    url = "postgresql+psycopg://hms_billing:hms_billing_local_dev@db:5432/hms_billing"

    def fail(command, timeout=None, **_):
        return subprocess.CompletedProcess(
            command, 1, f"connecting to {url}", "amqp://hms:hms_local_dev@rabbitmq:5672/ refused"
        )

    monkeypatch.setattr(prepare_stack.stack, "run_tree", fail)

    with pytest.raises(SystemExit) as failed:
        prepare_stack.compose("run", "-e", f"HMS_DATABASE_URL={url}", "billing")

    message = str(failed.value)
    assert "local_dev" not in message
    assert "postgresql+psycopg://hms_billing:***@db:5432/hms_billing" in message
    assert "amqp://hms:***@rabbitmq:5672/ refused" in message


def test_a_hung_command_ends_with_a_clear_error_without_database_passwords(monkeypatch):
    url = "postgresql+psycopg://hms_billing:hms_billing_local_dev@db:5432/hms_billing"

    def hang(command, timeout=None, **_):
        assert timeout == prepare_stack.COMPOSE_TIMEOUT_SECONDS
        raise subprocess.TimeoutExpired(command, timeout, f"connecting to {url}", "waiting")

    monkeypatch.setattr(prepare_stack.stack, "run_tree", hang)

    with pytest.raises(SystemExit, match="did not finish within") as failed:
        prepare_stack.compose("run", "-e", f"HMS_DATABASE_URL={url}", "billing")

    assert "local_dev" not in str(failed.value)
    assert "waiting" in str(failed.value)
    assert prepare_stack.COMPOSE_TIMEOUT_SECONDS > 600  # the import is one call


# --- The MS version ---------------------------------------------------------------

SERVICE_NAMES = ("patients", "scheduling", "admissions", "billing", "audit")
STOP_EVERYTHING = (
    "--profile m-sync --profile m-async --profile ms stop monolith monolith-async audit-worker"
    " patients scheduling admissions billing audit billing-worker ms-audit-worker"
    " gateway ms-gateway"
)


@pytest.mark.parametrize("version", ["m-sync", "m-async", "ms"])
def test_every_version_is_stopped_and_the_database_started_before_any_reset(monkeypatch, version):
    fake = FakeCompose(broker_running=True)

    assert prepare(monkeypatch, version, fake) == 0

    assert fake.index(STOP_EVERYTHING) < fake.index("DROP DATABASE")
    assert fake.index("up -d --wait db") < fake.index("DROP DATABASE")


def test_ms_recreates_migrates_starts_imports_settles_and_warms_up_in_order(monkeypatch):
    fake = FakeCompose(
        broker_running=True,
        outboxes={"hms_patients": ["p1"]},
        audited=[["p1"]],
    )

    assert prepare(monkeypatch, "ms", fake) == 0

    order = [
        fake.index(STOP_EVERYTHING),
        fake.index('DROP DATABASE IF EXISTS "hms_patients"'),
        fake.index("purge billing.admissions"),
        fake.index("run --rm --no-deps -T patients alembic"),
        fake.index(
            "--profile ms up -d patients scheduling admissions billing audit"
            " billing-worker ms-audit-worker ms-gateway"
        ),
        *(fake.index(f"healthy http://127.0.0.1:8100/health/{n}") for n in SERVICE_NAMES),
        fake.index(
            "exec -T patients python -m hms.tools.synthea_import --service patients /synthea"
        ),
        fake.index(
            "exec -T scheduling python -m hms.tools.synthea_import --service scheduling /synthea"
        ),
        fake.index("SELECT event_id FROM audit_log"),
        fake.index("warm up"),
    ]
    assert order == sorted(order)
    dropped = [c.split('"')[1] for c in fake.calls if "DROP DATABASE" in c]
    assert dropped == [f"hms_{n}" for n in SERVICE_NAMES]
    assert not any("hms_mono" in c for c in fake.calls)


def test_ms_waits_until_each_outbox_event_has_its_audit_entry(monkeypatch, capsys):
    # The audit log holds more entries than the outboxes hold events from the start: only
    # comparing ids shows that `a1` is still missing in the first two polls.
    fake = FakeCompose(
        broker_running=True,
        outboxes={"hms_patients": ["p1"], "hms_admissions": ["a1"]},
        audited=[["p1", "other", "more"], ["p1", "other", "more"], ["p1", "a1", "other"]],
    )
    monkeypatch.setattr(prepare_stack, "SETTLE_POLL_SECONDS", 0.01)

    assert prepare(monkeypatch, "ms", fake) == 0

    polls = [c for c in fake.calls if "SELECT event_id FROM audit_log" in c]
    assert len(polls) == 3
    queried = {c.split(" -d ")[1].split()[0] for c in fake.calls if "FROM outbox" in c}
    assert queried == {f"hms_{n}" for n in SERVICE_NAMES}


def test_ms_names_the_service_whose_events_never_reach_the_audit_log(monkeypatch):
    fake = FakeCompose(
        broker_running=True,
        outboxes={"hms_patients": ["p1"], "hms_admissions": ["a1", "a2"]},
        audited=[["p1", "other", "more"]],
    )
    monkeypatch.setattr(prepare_stack, "SETTLE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(prepare_stack, "SETTLE_POLL_SECONDS", 0.01)

    with pytest.raises(SystemExit) as failed:
        prepare(monkeypatch, "ms", fake)

    message = str(failed.value)
    assert "admissions: 2" in message
    assert "patients" not in message
    assert "audit.all.dead" in message
    assert "warm up" not in fake.calls


class FakeHttp:
    """Stands in for urllib: answers the token request and each service."""

    def __init__(self, *failures: int) -> None:
        self.failures = list(failures)  # status codes answered before the 200s
        self.tokens_for: list[str] = []
        self.requests: list[tuple[str, str]] = []

    def __call__(self, request, data=None, timeout=None):
        if request.full_url == prepare_stack.TOKEN_URL:
            form = urllib.parse.parse_qs(request.data.decode())
            self.tokens_for.append(form["username"][0])
            return io.BytesIO(json.dumps({"access_token": f"tok-{form['username'][0]}"}).encode())
        url = request.full_url
        self.requests.append((url, request.get_header("Authorization")))
        if self.failures:
            raise urllib.error.HTTPError(url, self.failures.pop(0), "not yet", {}, None)
        response = io.BytesIO(b"[]")
        response.status = 200
        return response


def test_warm_up_asks_every_service_with_a_demo_users_token(monkeypatch):
    http = FakeHttp(503)  # the first token check may fail while the keys are fetched
    monkeypatch.setattr(urllib.request, "urlopen", http)
    monkeypatch.setattr(prepare_stack, "WARM_UP_RETRY_SECONDS", 0.01)

    prepare_stack.warm_up_services()

    gateway = "http://127.0.0.1:8100"
    paths = [url.removeprefix(gateway).split("?")[0] for url, _ in http.requests]
    assert paths == [
        "/patients",
        "/patients",
        "/practitioners",
        "/wards",
        "/billing/accounts",
        "/audit",
    ]
    assert set(http.tokens_for) == {"nurse.joy", "billing.bea", "auditor.ana"}
    assert http.requests[0][1] == "Bearer tok-nurse.joy"
    assert http.requests[-1][1] == "Bearer tok-auditor.ana"


def test_warm_up_fails_without_printing_the_token(monkeypatch, capsys):
    http = FakeHttp(*[503] * 1000)
    monkeypatch.setattr(urllib.request, "urlopen", http)
    monkeypatch.setattr(prepare_stack, "WARM_UP_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(prepare_stack, "WARM_UP_RETRY_SECONDS", 0.01)

    with pytest.raises(SystemExit) as failed:
        prepare_stack.warm_up_services()

    output = str(failed.value) + capsys.readouterr().out
    assert "/patients" in output and "503" in output
    assert "tok-" not in output
