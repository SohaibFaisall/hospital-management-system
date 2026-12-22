"""`loadtests/prepare_stack.py`: the order in which a stack is reset, with Docker faked."""

import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pika
import pytest
from pika.exceptions import AMQPConnectionError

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

    def __init__(self, *, broker_running: bool, unrecorded: int = 0) -> None:
        self.broker_running = broker_running
        self.unrecorded = unrecorded
        self.calls: list[str] = []

    def __call__(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        call = " ".join(args)
        self.calls.append(call)
        out = ""
        if "ps --status running -q rabbitmq" in call:
            out = "abc123\n" if self.broker_running else ""
        elif "NOT EXISTS" in call:
            out = f"{self.unrecorded}\n"
        return subprocess.CompletedProcess(args, 0, out, "")

    def index(self, fragment: str) -> int:
        return next(i for i, call in enumerate(self.calls) if fragment in call)


class FakeBroker:
    """Stands in for pika.BlockingConnection; purges are logged with the compose calls."""

    def __init__(self, fake: FakeCompose, *, reachable: bool = True) -> None:
        self.fake = fake
        self.reachable = reachable

    def __call__(self, parameters):
        if not self.reachable:
            raise AMQPConnectionError("still booting")
        connection = MagicMock()
        connection.channel.return_value.queue_purge.side_effect = lambda name: (
            self.fake.calls.append(f"purge {name}")
        )
        return connection


def prepare(monkeypatch, version: str, fake: FakeCompose, *, reachable: bool = True) -> int:
    monkeypatch.setattr(pika, "BlockingConnection", FakeBroker(fake, reachable=reachable))
    monkeypatch.setattr(prepare_stack, "compose", fake)
    monkeypatch.setattr(prepare_stack, "wait_healthy", lambda url: None)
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


def test_a_version_that_is_not_wired_up_touches_nothing(monkeypatch):
    fake = FakeCompose(broker_running=True)

    with pytest.raises(SystemExit):
        prepare(monkeypatch, "ms", fake)

    assert fake.calls == []


def test_ms_migrates_each_service_database_as_its_own_role(monkeypatch):
    fake = FakeCompose(broker_running=False)
    monkeypatch.setattr(prepare_stack, "compose", fake)

    prepare_stack.VERSIONS["ms"].migrate()

    assert fake.calls == [
        "--profile m-sync run --rm --no-deps -T"
        f" -e HMS_DATABASE_URL=postgresql+psycopg://hms_{name}:hms_{name}_local_dev@db:5432/hms_{name}"
        f" monolith alembic -c alembic_services.ini -x service={name} upgrade head"
        for name in ("patients", "scheduling", "admissions", "billing", "audit")
    ]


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

    def fail(command, **_):
        return subprocess.CompletedProcess(
            command, 1, f"connecting to {url}", "amqp://hms:hms_local_dev@rabbitmq:5672/ refused"
        )

    monkeypatch.setattr(subprocess, "run", fail)

    with pytest.raises(SystemExit) as failed:
        prepare_stack.compose("run", "-e", f"HMS_DATABASE_URL={url}", "billing")

    message = str(failed.value)
    assert "local_dev" not in message
    assert "postgresql+psycopg://hms_billing:***@db:5432/hms_billing" in message
    assert "amqp://hms:***@rabbitmq:5672/ refused" in message
