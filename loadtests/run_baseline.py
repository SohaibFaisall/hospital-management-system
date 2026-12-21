"""Run the Locust traffic model at stepped load and write a results folder.

    python loadtests/run_baseline.py --label "monolith, 4 workers"

Each step runs Locust headless for a fixed time with N simulated staff, while
host CPU is sampled once a second. Results go to loadtests/results/<timestamp>/:
raw Locust CSVs per step, plus summary.md and summary.json for comparison with
Phase 2. The API, PostgreSQL and Keycloak must already be running.
"""

import argparse
import csv
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
LOCUSTFILE = ROOT / "locustfile.py"
DOCKER_DESKTOP_BIN = Path("C:/Program Files/Docker/Docker/resources/bin")
MEMORY_UNITS_MB = {
    "B": 1 / 2**20,
    "KIB": 1 / 1024,
    "MIB": 1.0,
    "GIB": 1024.0,
    "KB": 1000 / 2**20,
    "MB": 1e6 / 2**20,
    "GB": 1e9 / 2**20,
}


def sample_cpu(stop: threading.Event, samples: list[float]) -> None:
    psutil.cpu_percent(interval=None)
    while not stop.wait(1.0):
        samples.append(psutil.cpu_percent(interval=None))


def parse_docker_stats(line: str) -> tuple[str, float, float]:
    """One line of `docker stats --no-stream --format json` -> (container, CPU %, memory MB)."""
    row = json.loads(line)
    used = row["MemUsage"].split("/")[0].strip()
    number = used.rstrip("BKMGiXx") or "0"
    unit = used[len(number) :].upper()
    return row["Name"], float(row["CPUPerc"].rstrip("%")), float(number) * MEMORY_UNITS_MB[unit]


def summarise_containers(
    samples: list[tuple[str, float, float]],
) -> dict[str, dict[str, float]]:
    by_container: dict[str, list[tuple[float, float]]] = {}
    for name, cpu, mem_mb in samples:
        by_container.setdefault(name, []).append((cpu, mem_mb))
    return {
        name: {
            "cpu_mean": round(statistics.fmean(cpu for cpu, _ in rows), 1),
            "cpu_max": max(cpu for cpu, _ in rows),
            "mem_max_mb": max(mem for _, mem in rows),
        }
        for name, rows in by_container.items()
    }


def docker_executable() -> str:
    found = shutil.which("docker")
    if found:
        return found
    fallback = DOCKER_DESKTOP_BIN / "docker.exe"
    return str(fallback) if fallback.exists() else "docker"


def sample_containers(stop: threading.Event, samples: list[tuple[str, float, float]]) -> None:
    """`docker stats --no-stream` already takes about a second, so loop without extra sleep."""
    docker = docker_executable()
    while not stop.is_set():
        result = subprocess.run(
            [docker, "stats", "--no-stream", "--format", "json"],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "PATH": f"{DOCKER_DESKTOP_BIN}{os.pathsep}{os.environ['PATH']}"},
        )
        for line in result.stdout.splitlines():
            if line.strip():
                samples.append(parse_docker_stats(line))
        stop.wait(0.2)


def run_step(host: str, users: int, seconds: int, prefix: Path, docker_stats: bool = False) -> dict:
    samples: list[float] = []
    container_samples: list[tuple[str, float, float]] = []
    stop = threading.Event()
    samplers = [threading.Thread(target=sample_cpu, args=(stop, samples), daemon=True)]
    if docker_stats:
        samplers.append(
            threading.Thread(target=sample_containers, args=(stop, container_samples), daemon=True)
        )
    for sampler in samplers:
        sampler.start()
    subprocess.run(
        [
            sys.executable,
            "-m",
            "locust",
            "-f",
            str(LOCUSTFILE),
            "--host",
            host,
            "--headless",
            "--users",
            str(users),
            "--spawn-rate",
            str(users),
            "--run-time",
            f"{seconds}s",
            "--csv",
            str(prefix),
            "--only-summary",
            "--loglevel",
            "WARNING",
        ],
        check=False,
    )
    stop.set()
    for sampler in samplers:
        sampler.join()
    step = read_step(prefix, users, samples)
    if docker_stats:
        step["containers"] = summarise_containers(container_samples)
    return step


def ms(value: str) -> float:
    # Locust writes N/A when no request completed in the step (a total stall).
    return float(value) if value not in ("", "N/A") else float("nan")


def read_step(prefix: Path, users: int, cpu_samples: list[float]) -> dict:
    rows = list(csv.DictReader(prefix.with_name(prefix.name + "_stats.csv").open()))
    total = next(r for r in rows if r["Name"] == "Aggregated")
    return {
        "users": users,
        "requests": int(total["Request Count"]),
        "failures": int(total["Failure Count"]),
        "rps": float(total["Requests/s"]),
        "p50_ms": ms(total["50%"]),
        "p95_ms": ms(total["95%"]),
        "p99_ms": ms(total["99%"]),
        "cpu_mean_pct": round(statistics.fmean(cpu_samples), 1) if cpu_samples else None,
        "cpu_max_pct": max(cpu_samples, default=None),
        "endpoints": {
            r["Name"]: {
                "requests": int(r["Request Count"]),
                "failures": int(r["Failure Count"]),
                "p50_ms": ms(r["50%"]),
                "p95_ms": ms(r["95%"]),
            }
            for r in rows
            if r["Name"] != "Aggregated"
        },
    }


def git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT
    )
    return result.stdout.strip() or "unknown"


def fmt(value: float | None, suffix: str = "") -> str:
    if value is None or value != value:  # None, or NaN for a stalled step
        return "—"
    return f"{value:.0f}{suffix}"


def write_summary(out: Path, meta: dict, steps: list[dict]) -> None:
    (out / "summary.json").write_text(json.dumps({"meta": meta, "steps": steps}, indent=2))
    lines = [
        f"# Load test: {meta['label']}",
        "",
        f"- Started: {meta['started']}  ·  commit `{meta['commit']}`  ·  "
        f"{meta['step_seconds']} s per step, after a {meta['warmup_seconds']} s warm-up",
        f"- Machine: {meta['cpu']}, {meta['cores']} logical cores, {meta['ram_gb']} GB RAM, "
        f"{meta['os']}",
        "- Load generator, API, PostgreSQL and Keycloak all on this one machine",
        "",
        "| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in steps:
        lines.append(
            f"| {s['users']} | {s['requests']} | {s['failures']} | {s['rps']:.1f} | "
            f"{fmt(s['p50_ms'])} | {fmt(s['p95_ms'])} | {fmt(s['p99_ms'])} | "
            f"{fmt(s['cpu_mean_pct'], '%')} / {fmt(s['cpu_max_pct'], '%')} |"
        )
    if any("containers" in s for s in steps):
        lines += [
            "",
            "## Containers (docker stats, CPU as % of one core)",
            "",
            "| Staff | Container | CPU mean | CPU max | Memory max MB |",
            "|---:|---|---:|---:|---:|",
        ]
        for s in steps:
            for name, c in sorted(s.get("containers", {}).items()):
                lines.append(
                    f"| {s['users']} | `{name}` | {c['cpu_mean']:.0f}% | {c['cpu_max']:.0f}% | "
                    f"{c['mem_max_mb']:.0f} |"
                )
    top = max(steps, key=lambda s: s["requests"] > 0 and s["users"])  # largest step with data
    lines += [
        "",
        f"## Endpoints at {top['users']} staff (slowest p95 first)",
        "",
        "| Endpoint | Requests | Failures | p50 ms | p95 ms |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, e in sorted(top["endpoints"].items(), key=lambda kv: -kv[1]["p95_ms"]):
        lines.append(
            f"| `{name}` | {e['requests']} | {e['failures']} | "
            f"{e['p50_ms']:.0f} | {e['p95_ms']:.0f} |"
        )
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", default="http://127.0.0.1:8000")
    parser.add_argument("--steps", default="5,10,25,50", help="simulated staff per step")
    parser.add_argument("--step-seconds", type=int, default=60)
    parser.add_argument(
        "--warmup-seconds",
        type=int,
        default=20,
        help="unmeasured run first: every worker fetches signing keys and opens DB connections",
    )
    parser.add_argument(
        "--docker-stats",
        action="store_true",
        help="also sample every running container's CPU and memory (docker stats) per step",
    )
    parser.add_argument("--label", required=True, help="what was tested, e.g. server config")
    args = parser.parse_args()

    started = datetime.now()
    out = ROOT / "results" / started.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    meta = {
        "label": args.label,
        "started": started.isoformat(timespec="seconds"),
        "commit": git_commit(),
        "step_seconds": args.step_seconds,
        "warmup_seconds": args.warmup_seconds,
        "cpu": platform.processor() or platform.machine(),
        "cores": psutil.cpu_count(),
        "ram_gb": round(psutil.virtual_memory().total / 2**30, 1),
        "os": f"{platform.system()} {platform.release()}",
        "docker_stats": args.docker_stats,
    }
    if args.warmup_seconds:
        print(f"--- warm-up, {args.warmup_seconds} s (not measured)", flush=True)
        run_step(args.host, 8, args.warmup_seconds, out / "warmup")
    steps = []
    for users in (int(n) for n in args.steps.split(",")):
        print(f"--- {users} staff for {args.step_seconds} s", flush=True)
        steps.append(
            run_step(
                args.host, users, args.step_seconds, out / f"step_{users:03d}", args.docker_stats
            )
        )
        s = steps[-1]
        print(
            f"    {s['rps']:.1f} req/s, p95 {s['p95_ms']:.0f} ms, "
            f"{s['failures']} failures, CPU {s['cpu_mean_pct']}%",
            flush=True,
        )
        write_summary(out, meta, steps)
        time.sleep(5)  # let queues drain between steps
    print(f"Results: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
