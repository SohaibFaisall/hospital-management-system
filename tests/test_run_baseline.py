"""The load-test runner's per-container resource sampling (pure parsing and summarising)."""

import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

import run_baseline  # noqa: E402
from run_baseline import add_stats, parse_docker_stats, summarise_containers  # noqa: E402


def stats_line(name: str, cpu: str, mem: str) -> str:
    return (
        f'{{"Name":"{name}","CPUPerc":"{cpu}","MemUsage":"{mem}",'
        f'"MemPerc":"26.3%","NetIO":"1kB / 2kB"}}'
    )


def test_parses_docker_stats_json():
    line = stats_line("hms-monolith-1", "123.45%", "512.3MiB / 1.9GiB")
    assert parse_docker_stats(line) == ("hms-monolith-1", 123.45, 512.3)


@pytest.mark.parametrize(
    ("usage", "expected_mb"),
    [("1.5GiB / 1.9GiB", 1536.0), ("900KiB / 1.9GiB", 900 / 1024), ("0B / 1.9GiB", 0.0)],
)
def test_parses_other_memory_units(usage, expected_mb):
    _, _, mem = parse_docker_stats(stats_line("hms-db-1", "0.00%", usage))
    assert mem == pytest.approx(expected_mb)


def test_summarises_per_container():
    samples = [
        ("hms-monolith-1", 100.0, 500.0),
        ("hms-gateway-1", 2.0, 10.0),
        ("hms-monolith-1", 200.0, 700.0),
        ("hms-monolith-1", 300.0, 600.0),
    ]
    summary = summarise_containers(samples)
    assert summary["hms-monolith-1"] == {"cpu_mean": 200.0, "cpu_max": 300.0, "mem_max_mb": 700.0}
    assert summary["hms-gateway-1"] == {"cpu_mean": 2.0, "cpu_max": 2.0, "mem_max_mb": 10.0}


def test_the_sampler_counts_what_it_could_not_read():
    samples, errors = [], Counter()

    add_stats(0, stats_line("hms-db-1", "1.00%", "1MiB / 1GiB") + "\nnot json\n", samples, errors)
    add_stats(0, stats_line("hms-db-1", "--", "-- / --") + "\n", samples, errors)
    add_stats(1, "", samples, errors)

    assert samples == [("hms-db-1", 1.0, 1.0)]
    assert errors == {"unparsable_lines": 2, "failed_calls": 1}


def test_the_sampler_reads_only_this_compose_projects_containers(monkeypatch):
    calls = []
    stop = threading.Event()

    def docker(*args, **kwargs):
        calls.append(args)
        stop.set()
        return subprocess.CompletedProcess(args, 0, stats_line("hms-db-1", "1%", "1MiB / 1GiB"), "")

    monkeypatch.setattr(run_baseline.stack, "docker", docker)
    samples = []

    run_baseline.sample_containers(stop, samples, Counter(), ["id-1", "id-2"])

    assert calls == [("stats", "--no-stream", "--format", "json", "id-1", "id-2")]
    assert len(samples) == 1


def test_without_project_containers_nothing_is_sampled(monkeypatch):
    """`docker stats` without names would sample every container on the machine."""
    monkeypatch.setattr(run_baseline.stack, "docker", lambda *a, **k: pytest.fail("called"))
    errors = Counter()

    run_baseline.sample_containers(threading.Event(), [], errors, [])

    assert errors == {"failed_calls": 1}


def write_stats(prefix, requests, failures=0):
    prefix.with_name(prefix.name + "_stats.csv").write_text(
        f"Name,Request Count,Failure Count\nAggregated,{requests},{failures}\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize(("code", "requests"), [(0, 10), (1, 10), (0, 0)])
def test_failed_requests_or_a_stall_do_not_stop_the_runner(tmp_path, code, requests):
    write_stats(tmp_path / "step", requests)

    run_baseline.check_locust(code, tmp_path / "step")


@pytest.mark.parametrize(
    ("code", "requests"),
    [(2, 10), (3, 10), (1, 0), (1, None), (0, None)],  # None: no results file
)
def test_a_locust_run_that_did_not_work_stops_the_runner(tmp_path, code, requests):
    if requests is not None:
        write_stats(tmp_path / "step", requests)

    with pytest.raises(SystemExit, match="Locust"):
        run_baseline.check_locust(code, tmp_path / "step")


BASE_META = {
    "label": "test",
    "started": "2026-01-01T12:00:00",
    "commit": "abc1234",
    "step_seconds": 60,
    "warmup_seconds": 20,
    "cpu": "cpu",
    "cores": 4,
    "ram_gb": 8,
    "os": "os",
}
STEP = {
    "users": 5,
    "requests": 10,
    "failures": 0,
    "rps": 1.0,
    "p50_ms": 1.0,
    "p95_ms": 2.0,
    "p99_ms": 3.0,
    "cpu_mean_pct": 1.0,
    "cpu_max_pct": 2.0,
    "endpoints": {},
}


def test_a_plain_summary_says_nothing_about_lag_stack_or_sampler(tmp_path):
    run_baseline.write_summary(tmp_path, BASE_META, [STEP])

    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    for absent in ("lag", "Version", "sampler", "Image"):
        assert absent not in summary


def test_the_summary_shows_the_stack_the_lag_and_what_is_incomplete(tmp_path):
    meta = BASE_META | {
        "version": "ms",
        "image_ids": ["sha256:feed"],
        "image_is_current_build": False,
        "clean_tree": False,
        "containers": [{"service": "patients", "cpus": 0.7, "memory_mb": 480.0}],
        "lag_probe": True,
    }
    step = STEP | {
        "sampler_errors": {"failed_calls": 2},
        "audit_lag": {
            "events": 9,
            "missing": 4,
            "missing_billing": 1,
            "complete": False,
            "drain_seconds": None,
            "p50_s": 0.25,
            "p95_s": 1.5,
            "max_s": 2.0,
        },
        "invoice_lag": {
            "attempts": 5,
            "slots": 6,
            "discharges": 4,
            "missed": 2,
            "ok": 3,
            "failed": 1,
            "timed_out": 1,
            "cleanup_needed": 1,
            "complete": False,
            "requests": 40,
            "requests_per_s": 2.1,
            "poll_interval_s": 0.1,
            "timeout_s": 30.0,
            "p50_s": 0.4,
            "p95_s": 0.9,
            "max_s": 0.9,
        },
    }

    run_baseline.write_summary(tmp_path, meta, [step])

    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    for told in (
        "`ms`",
        "sha256:feed",
        "NOT the current `hms:dev`",
        "uncommitted changes",
        "| `patients` | 0.7 | 480 |",
        "failed_calls: 2",
        "| 5 | 9 | 4 | **incomplete** | 0.250 | 1.500 | 2.000 | not drained |",
        "| 5 | 6 | 4 | 3 | 1 | 1 | **incomplete** | 0.400 | 0.900 | 0.900 | 2.1 |",
    ):
        assert told in summary, told
