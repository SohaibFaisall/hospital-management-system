"""`loadtests/compare_results.py`: medians, ranges and which folders count."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

import compare_results  # noqa: E402
from compare_results import Range, compare  # noqa: E402

DATE = "20261223"


def test_the_range_is_the_median_and_the_extremes():
    assert Range.of([30, 10, 20]).text(0) == "20 (10 to 30)"


@pytest.mark.parametrize("second", [Range(5, 3, 9), Range(12, 3, 20), Range(9, 9, 12)])
def test_ranges_that_touch_are_not_told_apart(second):
    assert compare(Range(8, 7, 9), second, 0) == "overlap"


def test_a_direction_needs_ranges_that_do_not_touch():
    assert compare(Range(100, 90, 110), Range(150, 140, 160), 0) == "higher, +50%"
    assert compare(Range(100, 90, 110), Range(50, 40, 60), 0) == "lower, -50%"


def test_ranges_that_touch_as_printed_are_not_told_apart():
    first, second = Range(115.3, 111.2075, 122.9), Range(107.8, 102.0, 111.2044)

    assert compare(first, second, 1) == "overlap"
    assert compare(first, second, 4) == "lower, -7%"


@pytest.mark.parametrize(
    ("first", "second", "result"),
    [
        (Range(12, 11, 12), Range(13, 13, 15), "one rounding step apart"),
        (Range(12, 11, 12), Range(15, 14, 15), "higher, +25%"),
        (Range(92, 90, 95), Range(110, 100, 120), "higher, +20%"),
        (Range(300, 290, 310), Range(330, 320, 340), "one rounding step apart"),
        (Range(1400, 1100, 1400), Range(1500, 1500, 1800), "one rounding step apart"),
        (Range(1500, 1500, 1800), Range(1400, 1100, 1400), "one rounding step apart"),
        (Range(1400, 1100, 1400), Range(1600, 1600, 1800), "higher, +14%"),
    ],
)
def test_one_rounding_step_of_locust_is_not_a_direction(first, second, result):
    assert compare(first, second, 0, locust_ms=True) == result


@pytest.fixture
def results(tmp_path):
    for name in (
        f"{DATE}-010000-speed1-ms",
        f"{DATE}-020000-speed2-ms-replaced",
        f"{DATE}-030000-speed2-ms-discarded",
        f"{DATE}-040000-speed2-ms",
        f"{DATE}-050000-lag-ms-replaced",
        f"{DATE}-060000-speed1-m-sync",
        "20261221-010000-speed1-ms",
    ):
        (tmp_path / name).mkdir()
        (tmp_path / name / "summary.json").write_text('{"steps": []}')
    return tmp_path


def test_runs_that_were_set_aside_are_not_in_the_tables(results):
    runs = compare_results.speed_runs(results, DATE)

    assert [f.name for f, _ in runs["ms"]] == [
        f"{DATE}-010000-speed1-ms",
        f"{DATE}-040000-speed2-ms",
    ]
    assert [f.name for f, _ in runs["m-sync"]] == [f"{DATE}-060000-speed1-m-sync"]
    assert compare_results.folders(results, DATE, "lag-ms") == []


def test_the_application_tier_leaves_out_postgresql_and_keycloak():
    step = {
        "containers": {
            "hms-db-1": {"cpu_mean": 50},
            "hms-keycloak-1": {"cpu_mean": 5},
            "hms-patients-1": {"cpu_mean": 20},
            "hms-rabbitmq-1": {"cpu_mean": 4},
        }
    }

    assert compare_results.tier(step, "cpu_mean") == 24


@pytest.mark.parametrize(
    ("problems", "verdict"), [([], "passed"), (["1 event without an audit entry"], "FAILED")]
)
def test_a_loss_shows_in_the_list_of_folders(tmp_path, problems, verdict):
    (tmp_path / "end_check.json").write_text(json.dumps({"problems": problems}))

    assert compare_results.end_check(tmp_path) == verdict


def test_an_unread_check_of_a_fault_run_does_not_pass(tmp_path):
    unread = {"lost": None, "invoices_missing": None, "chain": None}
    (tmp_path / "fault.json").write_text(json.dumps(unread))

    assert compare_results.end_check(tmp_path) == "FAILED"


def fault_row(results: Path, service: str, queue: str, depths: list[int]) -> dict[str, str]:
    """The table row of a run in which the service returned at t=100, one sample a second."""
    folder = results / f"{DATE}-070000-fault-ms-{service}"
    folder.mkdir()
    fault = {
        "version": "ms", "service": service, "phases": {}, "times": {"back": 100.0},
        "drain_after_back_s": 1.25, "published": 9, "lost": {}, "discharged": 3,
        "invoices_missing": [], "chain": {"valid": True},
    }  # fmt: skip
    (folder / "fault.json").write_text(json.dumps(fault))
    other = {"audit.all": "billing.admissions", "billing.admissions": "audit.all"}[queue]
    lines = [f"t,unsent,{queue},{other}", "99.5,0,0,0"]
    lines += [f"{100.5 + i},0,{depth},7" for i, depth in enumerate(depths)]
    (folder / "backlog.csv").write_text("\n".join(lines))
    header, _, row = (line for line in compare_results.fault_section(results, DATE)[4:7])
    return dict(
        zip(
            (c.strip() for c in header.strip("|").split("|")),
            (c.strip() for c in row.strip("|").split("|")),
            strict=True,
        )
    )


OLD_EVENTS = "Events from before the return processed after, s"
EMPTY = "Queue first empty after, s"


@pytest.mark.parametrize(
    ("service", "queue"),
    [("ms-audit-worker", "audit.all"), ("billing-worker", "billing.admissions")],
)
def test_old_events_processed_and_an_empty_queue_are_two_times(tmp_path, service, queue):
    # Old events are done at 1.25 s, but newer ones still wait until the sample at 3.5 s. The
    # empty sample before the return and the depth of the other queue do not count.
    row = fault_row(tmp_path, service, queue, [5, 4, 2, 0, 1])

    assert (row[OLD_EVENTS], row[EMPTY]) == ("1.2", "3.5")


def test_a_queue_that_never_empties_is_told(tmp_path):
    row = fault_row(tmp_path, "ms-audit-worker", "audit.all", [5, 4])

    assert row[EMPTY] == "not seen empty"


def test_a_service_without_a_queue_has_no_time_for_one(tmp_path):
    assert fault_row(tmp_path, "patients", "audit.all", [0])[EMPTY] == "-"
