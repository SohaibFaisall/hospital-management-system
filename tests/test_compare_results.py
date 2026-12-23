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
    assert compare(Range(8, 7, 9), second) == "overlap"


def test_a_direction_needs_ranges_that_do_not_touch():
    assert compare(Range(100, 90, 110), Range(150, 140, 160)) == "higher, +50%"
    assert compare(Range(100, 90, 110), Range(50, 40, 60)) == "lower, -50%"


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
