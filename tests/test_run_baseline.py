"""The load-test runner's per-container resource sampling (pure parsing and summarising)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

from run_baseline import parse_docker_stats, summarise_containers  # noqa: E402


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
