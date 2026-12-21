"""`python -m hms.worker`: the audit worker's entry point."""

import signal
import threading
import time

import pytest

from hms import worker
from hms.config import Settings
from hms.shared import topology


@pytest.fixture
def restore_signal_handlers():
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    yield
    for number, handler in saved.items():
        signal.signal(number, handler)


def test_billing_is_not_available_until_the_services_split(capsys):
    assert worker.main(["billing"]) != 0

    assert "not available until the services split" in capsys.readouterr().err


def test_an_unknown_worker_is_refused(capsys):
    with pytest.raises(SystemExit) as refused:
        worker.main(["pharmacy"])

    assert refused.value.code != 0


def test_the_audit_consumer_reads_the_audit_queue_one_message_at_a_time():
    settings = Settings(database_url="sqlite://", audit_lock_timeout_ms=1234)

    consumer = worker.build_audit_consumer(settings)

    assert consumer.queue is topology.AUDIT_QUEUE
    assert consumer.prefetch == 1
    assert consumer.handler.keywords == {"lock_timeout_ms": 1234}


@pytest.mark.parametrize("signal_number", [signal.SIGTERM, signal.SIGINT])
def test_the_audit_worker_stops_cleanly_on_a_signal(
    monkeypatch, restore_signal_handlers, signal_number
):
    # No broker: the consumer keeps retrying, which is what a worker started first would do.
    monkeypatch.setenv("HMS_DATABASE_URL", "sqlite://")
    monkeypatch.setenv("HMS_RABBITMQ_URL", "amqp://hms:x@127.0.0.1:1/")
    monkeypatch.setattr(worker, "get_settings", lambda: Settings())
    threading.Timer(0.5, signal.raise_signal, args=(signal_number,)).start()

    started = time.monotonic()
    exit_code = worker.main(["audit"])

    assert exit_code == 0
    assert time.monotonic() - started < 10
