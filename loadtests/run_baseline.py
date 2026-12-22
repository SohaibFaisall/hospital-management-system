"""Run the Locust traffic model at stepped load and write a results folder.

    python loadtests/run_baseline.py --label "monolith, 4 workers"

Each step runs Locust headless for a fixed time with N simulated staff, while
host CPU is sampled once a second. Results go to loadtests/results/<timestamp>/:
raw Locust CSVs per step, plus summary.md and summary.json for comparison with
Phase 2. The API, PostgreSQL and Keycloak must already be running.

Against a Docker stack, name the version so that it is checked and recorded, with the images,
the containers' limits and whether the working tree was clean:

    python loadtests/run_baseline.py --host http://127.0.0.1:8100 --version ms \
        --docker-stats --lag-probe --label "microservices"

`--lag-probe` also measures the audit and invoice lag of each step (see lag_probe.py).
"""

import argparse
import csv
import json
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import lag_probe
import psutil
import stack

ROOT = Path(__file__).resolve().parent
LOCUSTFILE = ROOT / "locustfile.py"
REQUEST_LOG = ROOT / "request_log.py"
DOCKER_STATS_TIMEOUT_SECONDS = 30.0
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


def add_stats(
    returncode: int,
    stdout: str,
    samples: list[tuple[str, float, float]],
    errors: Counter,
) -> None:
    """One `docker stats` call's output into `samples`, counting what could not be read."""
    if returncode != 0:
        errors["failed_calls"] += 1
        return
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            samples.append(parse_docker_stats(line))
        except (ValueError, KeyError, TypeError):
            errors["unparsable_lines"] += 1


def sample_containers(
    stop: threading.Event,
    samples: list[tuple[str, float, float]],
    errors: Counter,
    containers: list[str],
) -> None:
    """`docker stats --no-stream` already takes about a second, so loop without extra sleep."""
    if not containers:  # without names, docker stats would sample every container there is
        errors["failed_calls"] += 1
        return
    while not stop.is_set():
        try:
            result = stack.docker(
                "stats", "--no-stream", "--format", "json", *containers,
                timeout=DOCKER_STATS_TIMEOUT_SECONDS,
            )  # fmt: skip
        except (OSError, subprocess.SubprocessError):
            errors["failed_calls"] += 1
        else:
            add_stats(result.returncode, result.stdout, samples, errors)
        stop.wait(0.2)


def check_locust(returncode: int, prefix: Path) -> None:
    """Stop the run if Locust did not run it. Its exit code 1 means some requests failed (or
    a task raised), which is a result; 2 and above mean it could not do its job."""
    if returncode not in (0, 1):
        raise SystemExit(
            f"Locust exited with code {returncode} in the {prefix.name} run; its messages are "
            "above. Is the stack up and loaded with data?"
        )
    stats = prefix.with_name(prefix.name + "_stats.csv")
    total = None
    if stats.exists():
        with stats.open(newline="", encoding="utf-8") as file:
            total = next((r for r in csv.DictReader(file) if r["Name"] == "Aggregated"), None)
    if total is None or (returncode == 1 and int(total["Request Count"]) == 0):
        raise SystemExit(
            f"Locust exited with code {returncode} in the {prefix.name} run without results."
        )


def run_step(
    host: str,
    users: int,
    seconds: int,
    prefix: Path,
    docker_stats: bool = False,
    traffic_marker: Path | None = None,
) -> dict:
    samples: list[float] = []
    container_samples: list[tuple[str, float, float]] = []
    sampler_errors: Counter = Counter()
    stop = threading.Event()
    samplers = [threading.Thread(target=sample_cpu, args=(stop, samples), daemon=True)]
    if docker_stats:
        try:
            containers = stack.project_container_ids()
        except (stack.StackError, OSError):
            containers = []
        samplers.append(
            threading.Thread(
                target=sample_containers,
                args=(stop, container_samples, sampler_errors, containers),
                daemon=True,
            )
        )
    locustfiles = str(LOCUSTFILE)
    environment = dict(os.environ)
    if traffic_marker is not None:  # a second file that only listens
        locustfiles += f",{REQUEST_LOG}"
        environment["LOADTEST_TRAFFIC_MARKER"] = str(traffic_marker)
    for sampler in samplers:
        sampler.start()
    try:
        finished = subprocess.run(
            [
                sys.executable,
                "-m",
                "locust",
                "-f",
                locustfiles,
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
            env=environment,
        )
    finally:
        stop.set()
        for sampler in samplers:
            sampler.join()
    check_locust(finished.returncode, prefix)
    step = read_step(prefix, users, samples)
    if docker_stats:
        step["containers"] = summarise_containers(container_samples)
        if sampler_errors:
            step["sampler_errors"] = dict(sampler_errors)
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
        *(stack.describe_stack(meta) if "version" in meta else []),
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
    for s in steps:
        if "sampler_errors" in s:
            counted = ", ".join(f"{k}: {v}" for k, v in sorted(s["sampler_errors"].items()))
            lines += ["", f"At {s['users']} staff the sampler could not read all: {counted}."]
    lines += lag_probe.summary_lines(steps)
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
    parser.add_argument(
        "--version",
        choices=stack.VERSIONS,
        help="the Docker stack's version: checked against what runs, and recorded",
    )
    parser.add_argument(
        "--lag-probe",
        action="store_true",
        help="also measure the audit and invoice lag of each step (needs --version)",
    )
    parser.add_argument(
        "--drain-timeout",
        type=float,
        default=lag_probe.DRAIN_TIMEOUT_SECONDS,
        help="with --lag-probe: the longest wait for a step's backlog",
    )
    parser.add_argument("--label", required=True, help="what was tested, e.g. server config")
    args = parser.parse_args()
    if args.lag_probe and not args.version:
        parser.error("--lag-probe needs --version")
    if args.version:
        problem = stack.mismatch(
            stack.Config(args.host.rstrip("/"), args.version),
            stack.running_services(),
            url_name="--host",
            version_name="--version",
        )
        if problem:
            raise SystemExit(problem)

    started = datetime.now()
    out = ROOT / "results" / started.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    meta = {
        "label": args.label,
        "started": started.isoformat(timespec="seconds"),
        "commit": stack.git_commit(),
        "step_seconds": args.step_seconds,
        "warmup_seconds": args.warmup_seconds,
        "cpu": platform.processor() or platform.machine(),
        "cores": psutil.cpu_count(),
        "ram_gb": round(psutil.virtual_memory().total / 2**30, 1),
        "os": f"{platform.system()} {platform.release()}",
        "docker_stats": args.docker_stats,
    }
    if args.version:
        meta |= stack.stack_info(args.version)
        if not meta["image_is_current_build"] or not meta["clean_tree"]:
            print(
                "WARNING: the images are not the current `hms:dev` build, or the working tree "
                "has uncommitted changes. These results are not those of a commit.",
                flush=True,
            )
    lag = None
    if args.lag_probe:
        meta["lag_probe"] = True
        lag = lag_probe.LagMeasurement(args.version, args.host, args.drain_timeout)
        lag.mark()
        lag.prepare()  # the probe's ward, bed and patient, before anything is measured
    if args.warmup_seconds:
        print(f"--- warm-up, {args.warmup_seconds} s (not measured)", flush=True)
        run_step(args.host, 8, args.warmup_seconds, out / "warmup")
    if lag and not lag.drain().complete:
        raise SystemExit("The backlog from before the first step did not drain.")
    steps = []
    for users in (int(n) for n in args.steps.split(",")):
        print(f"--- {users} staff for {args.step_seconds} s", flush=True)
        prefix = out / f"step_{users:03d}"
        marker = out / f"step_{users:03d}_traffic" if lag else None
        if lag:
            lag.begin(marker)
        step = run_step(args.host, users, args.step_seconds, prefix, args.docker_stats, marker)
        if lag:
            print("    waiting for the backlog to drain", flush=True)
            step |= lag.finish()
            for leftover in (marker, marker.with_name(marker.name + ".stopped")):
                leftover.unlink(missing_ok=True)
        steps.append(step)
        print(
            f"    {step['rps']:.1f} req/s, p95 {step['p95_ms']:.0f} ms, "
            f"{step['failures']} failures, CPU {step['cpu_mean_pct']}%",
            flush=True,
        )
        write_summary(out, meta, steps)
        if lag and not step["audit_lag"]["complete"]:
            raise SystemExit(
                f"The backlog of the {users}-staff step did not drain within "
                f"{args.drain_timeout:.0f} s. Later steps would carry it, so the run stops "
                f"here. Results so far: {out}"
            )
        time.sleep(5)  # let queues drain between steps
    if lag:
        lag.close()
    print(f"Results: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
