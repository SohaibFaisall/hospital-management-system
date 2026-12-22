"""What `run_baseline.py` does not record about a measured run: the state of the host and the
containers around it, and whether the system lost anything under the load.

    python loadtests/run_record.py --version ms --out loadtests/results/<folder>

The command waits for the background work to end, then checks that every outbox event has an
audit entry, every discharged admission has exactly one invoice, the hash chain is valid and
the dead-letter queues are empty. It writes `end_check.json` to the folder and exits with code
1 if anything is wrong. It runs after the measurement, so it costs the numbers nothing.
"""

import argparse
import json
import sys
import time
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
