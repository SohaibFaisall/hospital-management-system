"""The fault-isolation runner's phases, report and safety rules, without a running stack."""

import argparse
import contextlib
import ctypes
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

import fault_test  # noqa: E402

TIMES = fault_test.Timeline(
    traffic_start=1000.0,
    stop_issued=1060.0,
    stopped=1070.0,
    start_issued=1130.0,
    back=1140.0,
    end=1260.0,
)


@pytest.mark.parametrize(
    ("start", "end", "phase"),
    [
        (1010.0, 1010.1, "healthy"),
        (1059.9, 1060.0, "healthy"),  # over when the stop was issued
        (1059.9, 1060.1, "stopping"),
        (1069.0, 1100.0, "stopping"),  # began before the service had stopped
        (1070.0, 1070.1, "down"),
        (1129.0, 1130.0, "down"),
        (1129.0, 1131.0, "starting"),
        (1139.0, 1200.0, "starting"),
        (1140.0, 1140.1, "recovery"),
        (1050.0, 1200.0, "stopping"),  # across both changes: the first one counts
    ],
)
def test_a_request_belongs_to_the_phase_its_whole_span_fits(start, end, phase):
    assert fault_test.phase_of(start, end, TIMES) == phase


REQUEST_LOG = """start,response_time_ms,method,name,status,failed
1010.000,100,GET,GET /wards,200,0
1020.000,100,GET,GET /wards,200,0
1059.950,100,GET,GET /wards,200,0
1080.000,5,GET,GET /wards,502,1
1090.000,5,GET,GET /wards,503,1
1090.500,5,POST,POST /admissions,503,1
1091.000,2000,POST,POST /admissions,0,1
1150.000,50,GET,GET /wards,200,0
1151.000,50,POST,POST /admissions,201,0
"""


def test_fault_report_phases(tmp_path):
    log = tmp_path / "requests.csv"
    log.write_text(REQUEST_LOG, encoding="utf-8")

    table = fault_test.phase_table(fault_test.read_requests(log), TIMES)

    wards, admissions = table["GET /wards"], table["POST /admissions"]
    assert (wards["healthy"].requests, wards["healthy"].failures) == (2, 0)
    assert (wards["stopping"].requests, wards["stopping"].failures) == (1, 0)
    assert (wards["down"].requests, wards["down"].failures) == (2, 2)
    assert wards["down"].by_status == {502: 1, 503: 1}
    assert (wards["recovery"].requests, wards["recovery"].failures) == (1, 0)
    assert admissions["down"].by_status == {503: 1, 0: 1}
    assert (admissions["healthy"].requests, admissions["recovery"].requests) == (0, 1)


def result(**changes):
    values = {
        "version": "ms",
        "service": "patients",
        "users": 50,
        "started": "2026-01-01T12:00:00",
        "stack": {
            "commit": "abc1234",
            "clean_tree": True,
            "image_ids": ["sha256:feed"],
            "image_is_current_build": True,
            "containers": [{"service": "patients", "cpus": 0.7, "memory_mb": 480.0}],
        },
        "times": TIMES,
        "requests": [],
        "series": [
            {"t": 1001.0, "unsent": 0, "audit.all": 0, "billing.admissions": 0},
            {"t": 1101.0, "unsent": 41, "audit.all": 7, "billing.admissions": 3},
        ],
        "sample_errors": 0,
        "drain_after_back_s": 4.5,
        "drained_under_load": True,
        "final_drain": fault_test.lag_probe.Drain(1.0, 0, 0, 0),
        "published": 100,
        "audit_rows": 100,
        "locust_discharges": 10,
        "discharged_before": 0,
        "lost": {},
        "unexpected_audit_entries": 0,
        "discharged": 10,
        "invoices_missing": [],
        "invoices_repeated": [],
        "chain": {"valid": True, "entries_checked": 100, "first_invalid_entry_id": None},
        "dead_letters": {"audit.all.dead": 0, "billing.admissions.dead": 0, "hms.unrouted": 0},
        "locust_differences": [],
        "other_problems": [],
    }
    return values | changes


def test_nothing_lost_passes():
    assert fault_test.problems(result()) == []
    assert "**PASSED**" in fault_test.build_report(result())


@pytest.mark.parametrize(
    ("changes", "told"),
    [
        ({"lost": {"hms_patients": ["ev-1", "ev-2"]}}, "2 events have no audit entry"),
        ({"invoices_missing": ["stay-1"]}, "1 discharged admissions have no invoice"),
        ({"invoices_repeated": ["stay-1"]}, "1 admissions have more than one invoice"),
        ({"chain": {"valid": False, "first_invalid_entry_id": 7}}, "chain is broken at entry 7"),
        ({"chain": None}, "chain could not be verified"),
        ({"dead_letters": {"audit.all.dead": 3}}, "3 messages in audit.all.dead"),
        ({"dead_letters": None}, "dead-letter queues could not be read"),
        ({"final_drain": fault_test.lag_probe.Drain(None, 5, 0, 0)}, "did not drain"),
        ({"other_problems": ["patients did not come back"]}, "patients did not come back"),
        (
            {"published": 0, "audit_rows": 0, "chain": {"valid": True, "entries_checked": 0}},
            "no events",
        ),
        ({"discharged": 0, "locust_discharges": 0}, "no discharged admission"),
        ({"unexpected_audit_entries": 500}, "500 audit entries have no outbox event"),
        ({"chain": {"valid": True, "entries_checked": 99}}, "checked 99 entries, not the 100"),
        ({"discharged": 9}, "gained 9 discharged admissions, fewer than the 10"),
        (  # an earlier run's discharges do not make up for this run's
            {"discharged": 25, "discharged_before": 20},
            "gained 5 discharged admissions, fewer than the 10",
        ),
        (
            {"final_drain": fault_test.lag_probe.Drain(None, 5, 0, 3, stale=True)},
            "may be out of date",
        ),
    ],
)
def test_any_loss_or_unfinished_check_fails_and_is_told_first(changes, told):
    values = result(**changes)

    assert any(told in problem for problem in fault_test.problems(values))
    report = fault_test.build_report(values)
    assert "**FAILED**" in report
    assert report.index(told) < report.index("## Phases")


def test_an_unread_discharge_count_is_unknown_not_negative():
    values = result(discharged=0, discharged_before=20, invoices_missing=None)

    line = next(
        line for line in fault_test.build_report(values).splitlines() if "Discharged adm" in line
    )

    assert line.startswith("- Discharged admissions: unknown (Locust saw 10 ")
    assert "-20" not in line


def test_the_report_says_what_was_run_and_what_was_not_measured():
    report = fault_test.build_report(
        result(requests=fault_test.parse_requests(REQUEST_LOG.splitlines()))
    )

    for told in (
        "`ms`",
        "`abc1234`",
        "sha256:feed",
        "| `patients` | 0.7 | 480 |",
        "healthy | 60.0",
        "down | 60.0",
        "recovery | 120.0",
        "| `GET /wards` |",
        "502: 1",
        "41",
        "4.5 s",
        "## Not measured",
    ):
        assert told in report, told


@pytest.mark.parametrize(
    ("version", "service"),
    [("ms", "patients"), ("ms", "billing-worker"), ("m-async", "audit-worker")],
)
def test_a_service_of_the_named_version_may_be_stopped(version, service):
    fault_test.check_service(version, service)


@pytest.mark.parametrize(
    ("version", "service"),
    [
        ("ms", "db"),
        ("ms", "keycloak"),
        ("ms", "rabbitmq"),
        ("ms", "audit-worker"),
        ("m-async", "patients"),
        ("m-async", "monolith-async"),
        ("m-sync", "audit-worker"),
        ("m-sync", "monolith"),
    ],
)
def test_nothing_else_may_be_stopped(version, service):
    with pytest.raises(ValueError):
        fault_test.check_service(version, service)


@pytest.mark.parametrize("error", [RuntimeError("a check failed"), KeyboardInterrupt()])
def test_the_stopped_service_is_started_again_whatever_happens(monkeypatch, error):
    docker = fake_docker(monkeypatch)

    with pytest.raises(type(error)), fault_test.stopped("ms", "patients", {}):
        raise error

    assert docker.calls == ["stop", "start"]
    assert docker.running


def test_a_stop_that_fails_still_starts_the_service_again(monkeypatch):
    docker = fake_docker(monkeypatch, stop_raises=KeyboardInterrupt())

    with pytest.raises(KeyboardInterrupt), fault_test.stopped("ms", "patients", {}):
        pytest.fail("the block must not run")

    assert docker.calls == ["stop", "stop", "start"]
    assert docker.running


class FakeDocker:
    """One service. A `stop` that raises has already sent SIGTERM: the container goes on
    shutting down, a `start` meanwhile does nothing, and only a `stop` waits for the end."""

    def __init__(self, stop_raises=None, failing_starts=0):
        self.state, self.calls = "running", []
        self.stop_raises, self.failing_starts = stop_raises, failing_starts

    @property
    def running(self):
        return self.state == "running"

    def compose(self, *args):
        verb = args[-2]
        self.calls.append(verb)
        if verb == "stop":
            if self.stop_raises is not None:
                error, self.stop_raises, self.state = self.stop_raises, None, "stopping"
                raise error
            self.state = "exited"
        elif self.failing_starts:
            self.failing_starts -= 1
            raise fault_test.stack.StackError("start failed")
        elif self.state == "stopping":
            self.state = "exited"  # too late: it was on its way down
        else:
            self.state = "running"
        return ""

    def running_services(self):
        return {"patients"} if self.running else set()


def fake_docker(monkeypatch, **behaviour):
    docker = FakeDocker(**behaviour)
    monkeypatch.setattr(fault_test.stack, "compose", docker.compose)
    monkeypatch.setattr(fault_test.stack, "running_services", docker.running_services)
    monkeypatch.setattr(fault_test.time, "sleep", lambda seconds: None)
    return docker


@pytest.mark.parametrize(
    "error", [KeyboardInterrupt(), fault_test.stack.StackError("docker compose timed out")]
)
def test_an_interrupted_or_timed_out_stop_still_leaves_the_service_running(monkeypatch, error):
    docker = fake_docker(monkeypatch, stop_raises=error)

    with pytest.raises(type(error)), fault_test.stopped("ms", "patients", {}):
        pytest.fail("the block must not run")

    assert docker.running


def test_a_start_that_fails_is_tried_again(monkeypatch):
    docker = fake_docker(monkeypatch, failing_starts=2)
    marks = {}

    with fault_test.stopped("ms", "patients", marks):
        pass

    assert docker.calls == ["stop", "start", "start", "start"]
    assert docker.running


def test_a_service_that_cannot_be_started_is_told_with_the_command(monkeypatch, capsys):
    fake_docker(monkeypatch, failing_starts=100)

    with (
        pytest.raises(fault_test.stack.StackError, match="not running"),
        fault_test.stopped("ms", "patients", {}),
    ):
        pass

    assert "docker compose --profile ms start patients" in capsys.readouterr().err


def test_no_interrupt_reaches_the_restart(monkeypatch):
    docker = fake_docker(monkeypatch)
    names = [n for n in ("SIGINT", "SIGTERM", "SIGBREAK") if hasattr(signal, n)]
    before = [signal.getsignal(getattr(signal, n)) for n in names]
    during = []

    def compose(*args):
        if args[-2] == "start":
            during.extend(signal.getsignal(getattr(signal, n)) for n in names)
        return docker.compose(*args)

    monkeypatch.setattr(fault_test.stack, "compose", compose)

    with fault_test.stopped("ms", "patients", {}):
        pass

    assert during == [signal.SIG_IGN] * len(names)
    assert [signal.getsignal(getattr(signal, n)) for n in names] == before


def test_the_start_is_timed_as_it_is_issued(monkeypatch):
    docker = fake_docker(monkeypatch)
    now = [100.0]
    monkeypatch.setattr(fault_test.time, "time", lambda: now[0])
    issued = {}

    def compose(*args):
        issued[args[-2]] = now[0]
        now[0] += 3
        return docker.compose(*args)

    monkeypatch.setattr(fault_test.stack, "compose", compose)
    marks = {}

    with fault_test.stopped("ms", "patients", marks):
        now[0] += 60

    assert marks == {"stop_issued": 100.0, "stopped": 103.0, "start_issued": 163.0}
    assert issued["start"] == marks["start_issued"]


def test_the_report_says_what_a_504_is():
    assert "504" in fault_test.build_report(result()).split("## Failures by status code")[1][:300]


def test_successful_discharges_are_counted_from_the_log():
    requests = fault_test.parse_requests(
        [
            "start,response_time_ms,method,name,status,failed",
            "1,1,POST,POST /admissions/{id}/discharge,200,0",
            "2,1,POST,POST /admissions/{id}/discharge,503,1",
            "3,1,POST,POST /admissions,201,0",
        ]
    )

    assert fault_test.successful_discharges(requests) == 1


def test_a_run_on_a_stale_image_or_uncommitted_changes_is_warned_about(monkeypatch, capsys):
    class Stop(Exception):
        pass

    def stop(*args):
        raise Stop

    info = {"image_is_current_build": False, "clean_tree": True}
    monkeypatch.setattr(fault_test.stack, "stack_info", lambda version: info)
    monkeypatch.setattr(fault_test, "Monitor", stop)
    args = argparse.Namespace(host="http://x", version="ms", service="patients", users=1)

    with pytest.raises(Stop):
        fault_test.run(args, Path("unused"))

    assert "WARNING" in capsys.readouterr().out


def alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        # A killed process nobody has reaped yet still answers; it holds nothing.
        status = Path(f"/proc/{pid}/status")
        return not (status.exists() and "State:\tZ" in status.read_text())
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102  # timed out
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


# As `docker.exe` starts `docker-compose.exe`: a child that starts a child of its own, which
# inherits the output pipes. argv: where to write the grandchild's pid, and "stay" or "leave".
PARENT = """
import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
with open(sys.argv[1], "w") as file:
    file.write(str(child.pid))
print("printed before the hang", flush=True)
print("warned before the hang", file=sys.stderr, flush=True)
if sys.argv[2] == "stay":
    time.sleep(20)
"""


# A venv's Python on Windows may start the real one outside the job object (a Store Python
# does), which ends by parentage only while the parent is alive; `docker.exe` is no such
# program, so the parent that leaves is the base interpreter.
@pytest.mark.parametrize(
    "parent,python", [("stay", sys.executable), ("leave", sys._base_executable)]
)
def test_a_docker_call_that_times_out_ends_its_whole_process_tree(
    monkeypatch, tmp_path, parent, python
):
    monkeypatch.setattr(fault_test.stack, "docker_executable", lambda: python)
    pid_file = tmp_path / "grandchild"
    started = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired) as caught:
        fault_test.stack.docker("-c", PARENT, str(pid_file), parent, timeout=3)

    assert time.monotonic() - started < 9
    assert "printed before the hang" in caught.value.output
    assert "warned before the hang" in caught.value.stderr
    grandchild = int(pid_file.read_text())
    deadline = time.monotonic() + 3
    while alive(grandchild) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not alive(grandchild)


def test_the_call_returns_even_if_a_process_it_could_not_end_holds_the_output(
    monkeypatch, tmp_path
):
    stack = fault_test.stack
    monkeypatch.setattr(stack, "docker_executable", lambda: sys.executable)
    monkeypatch.setattr(stack, "KILL_WAIT_SECONDS", 1.0)
    monkeypatch.setattr(stack, "_end_tree", lambda process, job: process.kill())
    pid_file = tmp_path / "grandchild"
    started = time.monotonic()

    try:
        with pytest.raises(subprocess.TimeoutExpired) as caught:
            stack.docker("-c", PARENT, str(pid_file), "stay", timeout=3)

        assert time.monotonic() - started < 9
        assert "printed before the hang" in caught.value.output
    finally:  # the grandchild is this test's own
        with contextlib.suppress(OSError):
            os.kill(int(pid_file.read_text()), signal.SIGTERM)


def test_a_docker_call_that_ends_gives_its_output_and_exit_code(monkeypatch):
    monkeypatch.setattr(fault_test.stack, "docker_executable", lambda: sys.executable)
    script = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"

    result = fault_test.stack.docker("-c", script, timeout=20)

    assert (result.returncode, result.stdout, result.stderr) == (3, "out\n", "err\n")


def test_a_compose_timeout_is_a_clear_error_with_what_was_printed(monkeypatch):
    def hang(command, timeout=None, **options):
        raise subprocess.TimeoutExpired(command, timeout, "half a line", "still waiting")

    monkeypatch.setattr(fault_test.stack, "run_tree", hang)

    with pytest.raises(fault_test.stack.StackError, match="did not finish within") as caught:
        fault_test.stack.compose("stop", "patients")

    assert "half a line" in str(caught.value)
    assert "still waiting" in str(caught.value)
    assert fault_test.stack.COMPOSE_TIMEOUT_SECONDS > 30  # longer than the stop grace period


def test_an_inspect_that_hangs_is_a_clear_error(monkeypatch):
    def hang(command, timeout=None, **options):
        assert timeout == fault_test.stack.INSPECT_TIMEOUT_SECONDS
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(fault_test.stack, "run_tree", hang)
    monkeypatch.setattr(fault_test.stack, "project_container_ids", lambda: ["abc"])

    with pytest.raises(fault_test.stack.StackError, match="docker inspect abc did not finish"):
        fault_test.stack.stack_info("ms")


def test_a_stop_that_times_out_in_the_restart_does_not_skip_the_start(monkeypatch, capsys):
    calls = []

    def compose(*args):
        calls.append(args[-2])
        raise fault_test.stack.StackError(f"docker compose {args[-2]} did not finish within 120 s")

    monkeypatch.setattr(fault_test.stack, "compose", compose)
    monkeypatch.setattr(fault_test.time, "sleep", lambda seconds: None)

    with pytest.raises(fault_test.stack.StackError, match="not running"):
        fault_test.start_again("ms", "patients", {})

    assert calls == ["stop"] + ["start"] * fault_test.START_ATTEMPTS
    assert "docker compose --profile ms start patients" in capsys.readouterr().err


class StillStopping(FakeDocker):
    """The repeated `stop` fails too, and the container, still shutting down, is listed as
    running for a few more looks."""

    def __init__(self, looks):
        super().__init__(stop_raises=KeyboardInterrupt())
        self.looks = looks

    def compose(self, *args):
        if args[-2] == "stop" and self.state == "stopping":
            self.calls.append("stop")
            raise fault_test.stack.StackError("stop did not finish")
        if args[-2] == "start" and self.state == "stopping":
            self.calls.append("start")
            return ""  # nothing to do: it is still running
        return super().compose(*args)

    def running_services(self):
        if self.state == "stopping":
            self.looks -= 1
            if self.looks < 0:
                self.state = "exited"
        return {"patients"} if self.state != "exited" else set()


def test_a_container_still_shutting_down_is_not_counted_as_back(monkeypatch):
    docker = StillStopping(looks=5)
    monkeypatch.setattr(fault_test.stack, "compose", docker.compose)
    monkeypatch.setattr(fault_test.stack, "running_services", docker.running_services)
    monkeypatch.setattr(fault_test.time, "sleep", lambda seconds: None)

    with pytest.raises(KeyboardInterrupt), fault_test.stopped("ms", "patients", {}):
        pytest.fail("the block must not run")

    assert docker.running
    assert docker.calls.count("start") == 2


def test_lost_events_are_found_by_id_not_by_count():
    published = {"hms_patients": {"a", "b"}, "hms_billing": {"c"}}

    lost, unexpected = fault_test.compare_events(published, {"a", "c", "x"})

    assert lost == {"hms_patients": ["b"]}
    assert unexpected == 1


def test_every_discharged_admission_needs_exactly_one_invoice():
    missing, repeated = fault_test.compare_invoices(
        discharged={"a", "b", "c", "d"},
        invoiced={"a", "c", "d"},
        issued=["a", "c", "c"],  # d has an invoice but no InvoiceIssued event
    )

    assert missing == ["b", "d"]
    assert repeated == ["c"]


def test_the_log_is_checked_against_locusts_own_totals():
    requests = fault_test.parse_requests(REQUEST_LOG.splitlines())
    locust = {"GET /wards": (6, 2), "POST /admissions": (3, 2)}

    assert fault_test.locust_differences(requests, locust) == []
    differences = fault_test.locust_differences(requests, locust | {"GET /wards": (7, 2)})
    assert differences == ["GET /wards: Locust counted 7 requests and 2 failures, the log 6 and 2"]


def test_the_results_files_keep_the_failures_by_status(tmp_path):
    values = result(requests=fault_test.parse_requests(REQUEST_LOG.splitlines()))

    fault_test.write_results(tmp_path, values)

    saved = json.loads((tmp_path / "fault.json").read_text(encoding="utf-8"))
    assert saved["phases"]["GET /wards"]["down"] == {
        "requests": 2,
        "failures": 2,
        "by_status": {"502": 1, "503": 1},
    }
    assert (tmp_path / "fault_patients.md").exists()
    assert (tmp_path / "backlog.csv").read_text(encoding="utf-8").startswith("t,unsent,")
