"""What `run_baseline.py` does not record about a measured run: the state of the host and the
containers around it, and whether the system lost anything under the load.

    python loadtests/run_record.py --version ms --out loadtests/results/<folder>

The command waits for the background work to end, then checks that every outbox event has an
audit entry, every discharged admission has exactly one invoice, the hash chain is valid and
the dead-letter queues are empty. M-sync has no outbox and no broker: there it checks only the
chain, and that no discharged admission is without an invoice. It writes `end_check.json` to the
folder and exits with code 1 if anything is wrong. It runs after the measurement, so it costs the
numbers nothing.
"""

import argparse
import ctypes
import json
import struct
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import fault_test
import psutil
import stack

WAIT_SECONDS = 600.0
POLL_SECONDS = 2.0


def host_state(seconds: float) -> dict[str, Any]:
    """CPU over `seconds`, free memory and power, before a run starts."""
    battery = psutil.sensors_battery()
    psutil.cpu_percent(interval=None)
    samples = [psutil.cpu_percent(interval=1.0) for _ in range(round(seconds))]
    return {
        "cpu_mean_pct": round(sum(samples) / len(samples), 1),
        "cpu_max_pct": max(samples),
        "available_memory_mb": round(psutil.virtual_memory().available / 2**20),
        "mains_power": None if battery is None else battery.power_plugged,
    }


# --- other programs on the host ----------------------------------------------------------

# The rule of the measurement plan (its amendment gives the reasons).
MEAN_LIMIT_PCT = 50.0  # of one core, over the run
WINDOW_LIMIT_PCT = 100.0  # of one core, over any WINDOW_SECONDS
WINDOW_SECONDS = 60.0
SAMPLE_SECONDS = 5.0
# Part of the measurement, by the start of the program's name.
MEASUREMENT = ("com.docker", "docker", "vmmem", "python", "typeperf")
# Windows' own work, which carries the measured system's network, disk and memory.
WINDOWS = ("System", "Memory Compression", "MemCompression", "Idle", "Registry", "Secure System")

Sample = tuple[float, dict[tuple[int, int], tuple[str, float]]]


def parse_processes(data: bytes, base: int) -> dict[tuple[int, int], tuple[str, float]]:
    """SYSTEM_PROCESS_INFORMATION (64-bit) -> (pid, created): (name, CPU seconds)."""
    found, at = {}, 0
    while True:
        following = struct.unpack_from("<I", data, at)[0]
        created, user, kernel = struct.unpack_from("<qqq", data, at + 32)
        length, pointer = struct.unpack_from("<H6xQ", data, at + 56)
        pid = struct.unpack_from("<Q", data, at + 80)[0]
        start = pointer - base
        name = data[start : start + length].decode("utf-16-le", "replace") if pointer else "Idle"
        found[pid, created] = (name, (user + kernel) / 1e7)
        if not following:
            return found
        at += following


def read_processes() -> dict[tuple[int, int], tuple[str, float]]:
    """Every process of the host in one system call: a few milliseconds, where asking each
    process for its times takes a second of CPU."""
    size = 1 << 20
    while True:
        buffer = ctypes.create_string_buffer(size)
        status = ctypes.WinDLL("ntdll").NtQuerySystemInformation(
            5, buffer, ctypes.c_ulong(size), ctypes.byref(ctypes.c_ulong())
        )
        if status & 0xFFFFFFFF != 0xC0000004:  # STATUS_INFO_LENGTH_MISMATCH
            break
        size *= 2
    if status:
        raise OSError(f"NtQuerySystemInformation failed: {status & 0xFFFFFFFF:#x}")
    return parse_processes(buffer.raw, ctypes.addressof(buffer))


def used_between(first: Sample, second: Sample) -> dict[str, float]:
    """CPU seconds per program name. A process that began in between counts from its start."""
    used: dict[str, float] = {}
    for key, (name, seconds) in second[1].items():
        used[name] = used.get(name, 0.0) + seconds - first[1].get(key, (name, 0.0))[1]
    return used


def is_other(name: str) -> bool:
    return name not in WINDOWS and not name.lower().startswith(MEASUREMENT)


def outside_load(samples: list[Sample]) -> dict[str, Any]:
    """CPU of the programs outside the test, as % of one core, judged by the plan's rule."""
    if len(samples) < 2:
        return {"valid": False, "reason": "not recorded"}
    times = [t - samples[0][0] for t, _ in samples]
    other, windows, total = [0.0], [0.0], {}
    for first, second in zip(samples, samples[1:], strict=False):
        used = used_between(first, second)
        for name, seconds in used.items():
            total[name] = total.get(name, 0.0) + seconds
        other.append(other[-1] + sum(s for n, s in used.items() if is_other(n)))
        windows.append(windows[-1] + sum(s for n, s in used.items() if n in WINDOWS[:3]))
    mean = 100 * other[-1] / times[-1]
    busiest = mean if times[-1] < WINDOW_SECONDS else 0.0
    for i, start in enumerate(times):
        end = next((j for j in range(i, len(times)) if times[j] - start >= WINDOW_SECONDS), None)
        if end is not None:
            busiest = max(busiest, 100 * (other[end] - other[i]) / (times[end] - start))
    gap = max(b - a for a, b in zip(times, times[1:], strict=False))
    valid = mean <= MEAN_LIMIT_PCT and busiest <= WINDOW_LIMIT_PCT and gap < WINDOW_SECONDS
    return {
        "valid": valid,
        "mean_pct": round(mean, 1),
        "busiest_window_pct": round(busiest, 1),
        "windows_system_mean_pct": round(100 * windows[-1] / times[-1], 1),
        "samples": len(samples),
        "longest_gap_s": round(gap, 1),
        "limits": {"mean_pct": MEAN_LIMIT_PCT, "window_pct": WINDOW_LIMIT_PCT},
    }


class OutsideLoad(threading.Thread):
    """Samples the host's processes while a run lasts."""

    def __init__(self, read: Callable[[], dict] = read_processes) -> None:
        super().__init__(daemon=True)
        self.samples: list[Sample] = []
        self._read, self._halt = read, threading.Event()

    def run(self) -> None:
        while True:
            self.samples.append((time.monotonic(), self._read()))
            if self._halt.wait(SAMPLE_SECONDS):
                return

    def end(self) -> dict[str, Any]:
        self._halt.set()
        self.join(timeout=30)
        self.samples.append((time.monotonic(), self._read()))
        return outside_load(self.samples)


# --- containers and losses ---------------------------------------------------------------


def container_state(version: str) -> dict[str, dict[str, Any]]:
    """Per application container (and the broker): the kernel's CPU counters since the
    container started, and whether it was killed or restarted. The difference between two
    calls says how much of a run each spent held back by its CPU limit."""
    found = {}
    for service in sorted(stack.APP_SERVICES[version] | {"rabbitmq", "db", "keycloak"}):
        ids = stack.compose("--profile", version, "ps", "-q", service).split()
        if not ids:
            continue
        text = stack.docker("exec", ids[0], "cat", "/sys/fs/cgroup/cpu.stat", timeout=60).stdout
        counters = dict(line.split() for line in text.splitlines() if line)
        state = json.loads(stack.docker("inspect", ids[0], timeout=60).stdout)[0]
        found[service] = {
            "cpu_seconds": int(counters.get("usage_usec", 0)) / 1e6,
            "throttled_seconds": int(counters.get("throttled_usec", 0)) / 1e6,
            "oom_killed": state["State"]["OOMKilled"],
            "restarts": state["RestartCount"],
        }
    return found


def pending(version: str, db: stack.Postgres) -> tuple[int, int]:
    """(outbox events without an audit entry, discharged admissions without an invoice)."""
    databases = stack.databases(version)
    published = set()
    for name in databases.outbox:
        published |= {r[0] for r in db(name, "SELECT event_id FROM outbox")}
    audited = {r[0] for r in db(databases.audit, "SELECT event_id FROM audit_log")}
    discharged = fault_test.discharged_admissions(db, databases.admissions)
    sql = "SELECT admission_id FROM billing_accounts WHERE invoiced_at IS NOT NULL"
    invoiced = {r[0] for r in db(databases.billing, sql)}
    return len(published - audited), len(discharged - invoiced)


def wrong(version: str, found: dict[str, Any], left: tuple[int, int]) -> list[str]:
    if version == "m-sync":  # no outbox and no broker: only these can be checked
        problems = [f"{left[1]} discharged admissions have no invoice"] if left[1] else []
        if not found["chain"] or not found["chain"]["valid"]:
            problems.append("the audit hash chain is not valid, or could not be verified")
        return problems
    counts = {"other_problems": [], "discharged_before": 0, "locust_discharges": 0}
    counts |= {"locust_differences": [], "final_drain": fault_test.lag_probe.Drain(0, 0, 0, 0)}
    return fault_test.problems(counts | {"drain_after_back_s": 0.0} | found)


def end_check(version: str, host: str) -> dict[str, Any]:
    db = stack.Postgres()
    try:
        deadline, clear = time.monotonic() + WAIT_SECONDS, 0
        while clear < 2 and time.monotonic() < deadline:
            left = pending(version, db)
            clear = clear + 1 if left == (0, 0) else 0
            time.sleep(POLL_SECONDS)
    finally:
        db.close()
    found = fault_test.end_checks(version, host)
    problems = wrong(version, found, left)
    if version == "m-sync":  # what end_checks reads from an outbox does not exist here
        found = {"audit_rows": found["audit_rows"], "discharged": found["discharged"]} | {
            "chain": found["chain"]
        }
    return {
        "version": version,
        "still_without_audit_entry": left[0],
        "discharged_without_invoice": left[1],
        "problems": problems,
        **found,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", required=True, choices=stack.VERSIONS)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--host", default=f"http://{stack.GATEWAY_ADDRESS}")
    args = parser.parse_args()
    result = end_check(args.version, args.host)
    (args.out / "end_check.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    for problem in result["problems"]:
        print(f"!!! {problem}", flush=True)
    return 1 if result["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
