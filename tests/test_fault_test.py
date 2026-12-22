"""The fault-isolation runner's phases, report and safety rules, without a running stack."""

import json
import sys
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
    ],
)
def test_any_loss_or_unfinished_check_fails_and_is_told_first(changes, told):
    values = result(**changes)

    assert any(told in problem for problem in fault_test.problems(values))
    report = fault_test.build_report(values)
    assert "**FAILED**" in report
    assert report.index(told) < report.index("## Phases")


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
    calls = []
    monkeypatch.setattr(fault_test.stack, "compose", lambda *args: calls.append(args) or "")
    monkeypatch.setattr(fault_test.stack, "running_services", lambda: set())

    with pytest.raises(type(error)), fault_test.stopped("ms", "patients", {}):
        raise error

    assert [args[-2:] for args in calls] == [("stop", "patients"), ("start", "patients")]


def test_a_stop_that_fails_still_starts_the_service_again(monkeypatch):
    calls = []

    def compose(*args):
        calls.append(args[-2])
        if args[-2] == "stop":
            raise KeyboardInterrupt

    monkeypatch.setattr(fault_test.stack, "compose", compose)

    with pytest.raises(KeyboardInterrupt), fault_test.stopped("ms", "patients", {}):
        pytest.fail("the block must not run")

    assert calls == ["stop", "start"]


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
