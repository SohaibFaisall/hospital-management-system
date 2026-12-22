"""`loadtests/run_record.py`: what counts as a loss after a measured run."""

import sys
from pathlib import Path

import pytest

pytest.importorskip("psutil")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

import run_record  # noqa: E402

CHAIN = {"valid": True, "entries_checked": 100, "first_invalid_entry_id": None}
FOUND = {
    "published": 100, "audit_rows": 100, "lost": {}, "unexpected_audit_entries": 0,
    "discharged": 10, "invoices_missing": [], "invoices_repeated": [], "chain": CHAIN,
    "dead_letters": {"audit.all.dead": 0},
}  # fmt: skip


@pytest.mark.parametrize("version", ["m-sync", "m-async", "ms"])
def test_a_complete_system_has_no_problems(version):
    assert run_record.wrong(version, FOUND, (0, 0)) == []


@pytest.mark.parametrize("version", ["m-async", "ms"])
@pytest.mark.parametrize(
    "change",
    [
        {"lost": {"hms_mono": ["e1"]}},
        {"lost": None},
        {"invoices_missing": ["a1"]},
        {"chain": None},
        {"dead_letters": {"audit.all.dead": 1}},
    ],
)
def test_anything_lost_or_unchecked_is_a_problem(version, change):
    assert run_record.wrong(version, FOUND | change, (0, 0))


def test_m_sync_is_judged_by_its_chain_and_its_invoices():
    broken = FOUND | {"chain": CHAIN | {"valid": False}}
    assert run_record.wrong("m-sync", broken, (0, 0))
    assert run_record.wrong("m-sync", FOUND | {"chain": None}, (0, 0))
    assert run_record.wrong("m-sync", FOUND, (0, 3))
    # It has no outbox: what is read from one means nothing here.
    assert run_record.wrong("m-sync", FOUND | {"invoices_missing": ["a1"]}, (0, 0)) == []


def samples(*other: float, step: float = 5.0, name: str = "browser.exe") -> list:
    """`other`: the CPU seconds a program uses in each interval of `step` seconds."""
    found, seconds = [(0.0, {(1, 1): (name, 100.0)})], 100.0
    for index, used in enumerate(other, 1):
        seconds += used
        found.append((index * step, {(1, 1): (name, seconds)}))
    return found


def test_outside_load_is_a_share_of_one_core():
    load = run_record.outside_load(samples(*[2.0] * 24))

    assert load["valid"]
    assert (load["mean_pct"], load["busiest_window_pct"]) == (40.0, 40.0)


def test_a_run_over_the_mean_limit_is_not_valid():
    assert not run_record.outside_load(samples(*[2.6] * 24))["valid"]


def test_a_burst_as_long_as_a_step_is_not_hidden_by_the_mean():
    load = run_record.outside_load(samples(*[0.0] * 60, *[6.0] * 12, *[0.0] * 60))

    assert load["mean_pct"] < run_record.MEAN_LIMIT_PCT
    assert load["busiest_window_pct"] == 120.0
    assert not load["valid"]


@pytest.mark.parametrize(
    "name", ["com.docker.sailor.exe", "python.exe", "System", "Memory Compression", "vmmemWSL"]
)
def test_the_measurement_and_windows_itself_are_not_other_programs(name):
    load = run_record.outside_load(samples(*[5.0] * 24, name=name))

    assert load["valid"]
    assert load["mean_pct"] == 0


def test_a_program_started_during_the_run_counts():
    late = [(0.0, {}), (5.0, {(2, 9): ("browser.exe", 4.0)})]

    assert run_record.outside_load(late)["mean_pct"] == 80.0


def test_a_run_that_was_not_recorded_is_not_valid():
    assert not run_record.outside_load([])["valid"]
    assert not run_record.outside_load(samples(0.0, step=70.0))["valid"]


@pytest.mark.skipif(sys.platform != "win32", reason="reads Windows' process list")
def test_the_process_list_holds_this_process():
    import os

    import psutil

    mine = [v for (pid, _), v in run_record.read_processes().items() if pid == os.getpid()]

    assert len(mine) == 1
    assert mine[0][0].lower().startswith("python")
    times = psutil.Process().cpu_times()
    assert mine[0][1] == pytest.approx(times.user + times.system, abs=0.5)
