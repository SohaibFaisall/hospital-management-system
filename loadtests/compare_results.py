"""Build the comparison tables of the three versions from the results folders.

    python loadtests/compare_results.py 20261223 > loadtests/results/<ts>-comparison.md

Reads every folder whose name starts with the given date, except those set aside (`-discarded`
and `-replaced`), which are only listed: speed runs
(`<ts>-speed<n>-<version>`), delay runs (`<ts>-lag-<version>`) and fault runs
(`<ts>-fault-<version>-<service>`). It copies numbers and takes medians, minima and maxima; it
decides nothing except whether two ranges overlap.
"""

import argparse
import csv
import json
import re
import statistics
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RESULTS = Path(__file__).resolve().parent / "results"
VERSIONS = ("m-sync", "m-async", "ms")
NAMES = {"m-sync": "M-sync", "m-async": "M-async", "ms": "MS"}
PAIRS = (("m-sync", "m-async"), ("m-async", "ms"), ("m-sync", "ms"))
SHARED = {"hms-db-1", "hms-keycloak-1"}  # not part of the application tier
METRICS = (
    ("rps", "Requests per second", 1),
    ("p50_ms", "p50, ms", 0),
    ("p95_ms", "p95, ms", 0),
    ("p99_ms", "p99, ms", 0),
)
KEPT = r"(?<!-discarded)(?<!-replaced)"
NOT_RECORDED = "not recorded"
# The queue that fills while a worker is stopped. The other services have none.
QUEUE_OF = {
    "billing-worker": "billing.admissions",
    "audit-worker": "audit.all",
    "ms-audit-worker": "audit.all",
}
PHASES = ("healthy", "stopping", "down", "starting", "recovery")


@dataclass(frozen=True)
class Range:
    median: float
    low: float
    high: float

    @classmethod
    def of(cls, values: list[float]) -> "Range":
        return cls(statistics.median(values), min(values), max(values))

    def text(self, digits: int) -> str:
        return f"{self.median:.{digits}f} ({self.low:.{digits}f} to {self.high:.{digits}f})"


def rounding_step(milliseconds: float) -> int:
    """Locust keeps two significant digits of a response time from 100 ms on."""
    return 1 if milliseconds < 100 else 10 ** (len(str(int(milliseconds))) - 2)


def compare(first: Range, second: Range, digits: int, locust_ms: bool = False) -> str:
    """`second` against `first`: a direction only if the ranges, as printed, do not touch.
    With `locust_ms`, they must also be more than one rounding step of Locust apart."""
    lower, upper = sorted((first, second), key=lambda r: r.median)
    top, bottom = round(lower.high, digits), round(upper.low, digits)
    if bottom <= top:
        return "overlap"
    if locust_ms and bottom - top <= rounding_step(top):
        return "one rounding step apart"
    word = "higher" if second.median > first.median else "lower"
    if not first.median:
        return word
    return f"{word}, {100 * (second.median / first.median - 1):+.0f}%"


def read(folder: Path, name: str) -> dict[str, Any]:
    return json.loads((folder / name).read_text(encoding="utf-8"))


def folders(results: Path, date: str, pattern: str) -> list[Path]:
    """The kept folders of one kind, oldest first."""
    return sorted(
        f
        for f in results.iterdir()
        if f.is_dir() and re.fullmatch(rf"{date}-\d{{6}}-{pattern}", f.name)
    )


def speed_runs(results: Path, date: str) -> dict[str, list[tuple[Path, dict]]]:
    return {
        v: [(f, read(f, "summary.json")) for f in folders(results, date, rf"speed\d-{v}")]
        for v in VERSIONS
    }


def per_step(runs: list[tuple[Path, dict]], value: Callable[[dict], float]) -> dict[int, Range]:
    """users -> the range over the runs."""
    values: dict[int, list[float]] = {}
    for _, summary in runs:
        for step in summary["steps"]:
            values.setdefault(step["users"], []).append(value(step))
    return {users: Range.of(found) for users, found in values.items()}


def tier(step: dict, key: str, shared: bool = False) -> float:
    return sum(c[key] for name, c in step["containers"].items() if (name in SHARED) == shared)


def table(
    title: str, by_version: dict[str, dict[int, Range]], digits: int, locust_ms: bool = False
) -> list[str]:
    lines = [
        f"### {title}",
        "",
        "| Staff | "
        + " | ".join(NAMES[v] for v in VERSIONS)
        + " | "
        + " | ".join(f"{NAMES[a]} to {NAMES[b]}" for a, b in PAIRS)
        + " |",
        "|---:|" + "---:|" * 3 + "---|" * 3,
    ]
    for users in by_version["m-sync"]:
        cells = [by_version[v][users].text(digits) for v in VERSIONS]
        cells += [
            compare(by_version[a][users], by_version[b][users], digits, locust_ms) for a, b in PAIRS
        ]
        lines.append(f"| {users} | " + " | ".join(cells) + " |")
    return [*lines, ""]


def speed_section(runs: dict[str, list[tuple[Path, dict]]]) -> list[str]:
    counts = ", ".join(f"{NAMES[v]} {len(r)}" for v, r in runs.items())
    lines = [
        "## Speed runs",
        "",
        f"Median (minimum to maximum) of the runs of each version ({counts}). The last three "
        "columns compare two versions: `overlap` means that the ranges, as printed, touch, so the "
        "runs do not tell them apart. `one rounding step apart` is no clear difference either: "
        "Locust rounds response times to 1 ms below 100 ms, to 10 ms below 1 s and to 100 ms "
        "above.",
        "",
        "Simulated staff wait for each answer before they go on. A slow version therefore gets "
        "fewer requests, so throughput and response time are not independent, and CPU at 100 "
        "and 200 staff belongs to different amounts of work. Requests per second include "
        "failed requests.",
        "",
    ]
    for key, title, digits in METRICS:
        found = {v: per_step(r, lambda s, key=key: s[key]) for v, r in runs.items()}
        lines += table(title, found, digits, locust_ms=key.endswith("_ms"))
    lines += table(
        "Application-tier CPU, % of one core",
        {v: per_step(r, lambda s: tier(s, "cpu_mean")) for v, r in runs.items()},
        0,
    )
    lines += table(
        "Application-tier memory, MB (sum of each container's peak)",
        {v: per_step(r, lambda s: tier(s, "mem_max_mb")) for v, r in runs.items()},
        0,
    )
    lines += table(
        "PostgreSQL CPU, % of one core",
        {
            v: per_step(r, lambda s: s["containers"]["hms-db-1"]["cpu_mean"])
            for v, r in runs.items()
        },
        0,
    )
    lines += table(
        "Host CPU, % of the whole laptop",
        {v: per_step(r, lambda s: s["cpu_mean_pct"]) for v, r in runs.items()},
        0,
    )
    return [*lines, *failures(runs), *endpoints(runs, 100), *endpoints(runs, 200), *throttled(runs)]


def failures(runs: dict[str, list[tuple[Path, dict]]]) -> list[str]:
    lines = [
        "### Failed requests, run by run",
        "",
        "| Staff | " + " | ".join(NAMES[v] for v in VERSIONS) + " |",
        "|---:|---|---|---|",
    ]
    for index, step in enumerate(runs["m-sync"][0][1]["steps"]):
        cells = [
            ", ".join(
                f"{s['steps'][index]['failures']} of {s['steps'][index]['requests']}"
                for _, s in runs[v]
            )
            for v in VERSIONS
        ]
        lines.append(f"| {step['users']} | " + " | ".join(cells) + " |")
    return [*lines, ""]


def endpoints(runs: dict[str, list[tuple[Path, dict]]], users: int) -> list[str]:
    found: dict[str, dict[str, list[float]]] = {}
    for version, those in runs.items():
        for _, summary in those:
            step = next(s for s in summary["steps"] if s["users"] == users)
            for name, endpoint in step["endpoints"].items():
                found.setdefault(name, {}).setdefault(version, []).append(endpoint["p50_ms"])
    lines = [
        f"### p50 per endpoint at {users} staff, ms",
        "",
        "| Endpoint | " + " | ".join(NAMES[v] for v in VERSIONS) + " |",
        "|---|---:|---:|---:|",
    ]
    for name, values in sorted(found.items()):
        cells = [Range.of(values[v]).text(0) if v in values else "-" for v in VERSIONS]
        lines.append(f"| `{name}` | " + " | ".join(cells) + " |")
    return [*lines, ""]


def throttled(runs: dict[str, list[tuple[Path, dict]]]) -> list[str]:
    lines = [
        "### Container CPU over the whole run (all steps and the warm-up)",
        "",
        "Seconds of CPU used, and seconds in which threads were held back by the container's "
        "CPU limit (summed over cores, so it can exceed the clock).",
        "",
        "| Version | Container | CPU s | Held back s |",
        "|---|---|---:|---:|",
    ]
    for version, those in runs.items():
        states = [read(folder, "environment.json")["containers"] for folder, _ in those]
        for name in states[0]:
            used, held = (
                Range.of([s[name][key] for s in states]).text(0)
                for key in ("cpu_seconds_in_run", "throttled_seconds_in_run")
            )
            lines.append(f"| {NAMES[version]} | `{name}` | {used} | {held} |")
    return [*lines, ""]


def seconds(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def lag_section(results: Path, date: str) -> list[str]:
    lines = ["## Delay runs", "", "One run of each version. Seconds; nearest-rank percentiles.", ""]
    for kind, title in (("audit_lag", "Audit delay"), ("invoice_lag", "Invoice delay")):
        lines += [
            f"### {title}",
            "",
            "| Staff | Version | Samples | p50 | p95 | max | Complete | Drain s |",
            "|---:|---|---:|---:|---:|---:|---|---:|",
        ]
        rows = []
        for version in VERSIONS:
            for folder in folders(results, date, f"lag-{version}"):
                for step in read(folder, "summary.json")["steps"]:
                    lag, drain = step[kind], step["audit_lag"]["drain_seconds"]
                    complete = "yes" if lag["complete"] else "NO"
                    rows.append(
                        (
                            step["users"],
                            VERSIONS.index(version),
                            (
                                f"| {step['users']} | {NAMES[version]} | "
                                f"{lag['events'] if kind == 'audit_lag' else lag['ok']} | "
                                f"{seconds(lag.get('p50_s'))} | {seconds(lag.get('p95_s'))} | "
                                f"{seconds(lag.get('max_s'))} | {complete} | "
                                f"{'not drained' if drain is None else f'{drain:.1f}'} |"
                            ),
                        )
                    )
        lines += [text for *_, text in sorted(rows)] + [""]
    return lines


def queue_empty_after(folder: Path, fault: dict[str, Any]) -> float | None:
    """Seconds from the worker's return to the first sample in which its queue was empty."""
    queue, back = QUEUE_OF[fault["service"]], fault["times"]["back"]
    with (folder / "backlog.csv").open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            if float(row["t"]) >= back and row[queue] == "0":
                return float(row["t"]) - back
    return None


def fault_section(results: Path, date: str) -> list[str]:
    lines = [
        "## Fault runs",
        "",
        "50 staff, one run each. Both times count from the return of the stopped service. The "
        "first ends when every event written before the return was processed. The second ends "
        "when the worker's queue was first seen empty (one sample a second, messages ready); "
        "new events kept arriving, so it is later. `patients` has no queue.",
        "",
        "| Stopped | Version | Failed while down | Failed healthy / recovery | "
        "Events from before the return processed after, s | Queue first empty after, s | "
        "Events | Lost | Discharged | Without invoice | Chain |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    detail: list[str] = []
    for folder in folders(results, date, rf"fault-.+{KEPT}"):
        fault = read(folder, "fault.json")

        def total(phase: str, key: str, fault: dict = fault) -> int:
            return sum(cells[phase][key] for cells in fault["phases"].values())

        drain, lost = fault["drain_after_back_s"], fault["lost"]
        missing, chain = fault["invoices_missing"], fault["chain"]
        if fault["service"] in QUEUE_OF:
            empty = queue_empty_after(folder, fault)
            emptied = "not seen empty" if empty is None else f"{empty:.1f}"
        else:
            emptied = "-"
        lines.append(
            f"| `{fault['service']}` | {NAMES[fault['version']]} | "
            f"{total('down', 'failures')} of {total('down', 'requests')} | "
            f"{total('healthy', 'failures')} / {total('recovery', 'failures')} | "
            f"{'not cleared' if drain is None else f'{drain:.1f}'} | {emptied} | "
            f"{fault['published']} | "
            f"{'unknown' if lost is None else sum(map(len, lost.values()))} | "
            f"{fault['discharged']} | {'unknown' if missing is None else len(missing)} | "
            f"{'valid' if chain and chain['valid'] else 'NOT VALID'} |"
        )
        detail += [
            "",
            f"### `{fault['service']}` stopped, {NAMES[fault['version']]}: failed of "
            "sent, by phase",
            "",
            "| Endpoint | " + " | ".join(PHASES) + " | Codes |",
            "|---|" + "---:|" * 5 + "---|",
        ]
        for name, cells in sorted(fault["phases"].items()):
            codes: dict[str, int] = {}
            for cell in cells.values():
                for code, count in cell["by_status"].items():
                    codes[code] = codes.get(code, 0) + count
            detail.append(
                f"| `{name}` | "
                + " | ".join(f"{cells[p]['failures']} of {cells[p]['requests']}" for p in PHASES)
                + " | "
                + (", ".join(f"{c}: {n}" for c, n in sorted(codes.items())) or "-")
                + " |"
            )
    return [*lines, *detail, ""]


def sources(results: Path, date: str) -> list[str]:
    """Every folder read, what ran in it, and the load from other programs."""
    lines = [
        "## Folders",
        "",
        "Other programs: CPU of everything outside the test, % of one core; mean over the run "
        "and in the busiest 60 s. End check: for M-async and MS, every event has its audit entry, "
        "the hash chain is valid, and no invoice is missing or repeated. M-sync has no outbox to "
        "compare, so only its chain and missing invoices were checked.",
        "",
        "| Folder | Commit | Clean code | Image | End check | Other programs, mean / busiest |",
        "|---|---|---|---|---|---:|",
    ]
    for folder in folders(results, date, rf"(speed|lag|fault).*{KEPT}"):
        if (folder / "summary.json").exists():
            info = read(folder, "summary.json")["meta"]
        else:
            info = read(folder, "fault.json")["stack"]
        images = ", ".join(i.removeprefix("sha256:")[:12] for i in info["image_ids"])
        clean = "yes" if info["clean_tree"] else "NO"
        lines.append(
            f"| `{folder.name}` | `{info['commit']}` | {clean} | `{images}` "
            f"| {end_check(folder)} | {outside(folder)} |"
        )
    lines += [
        "",
        "Set aside, not used above:",
        "",
        "| Folder | Reason | Other programs, mean / busiest |",
        "|---|---|---:|",
    ]
    for folder in folders(results, date, r"(speed|lag|fault).*-(discarded|replaced)"):
        load = outside(folder)
        if folder.name.endswith("-discarded"):
            reason = "mains power lost"
        elif load == NOT_RECORDED:
            reason = "other programs not recorded"
        else:
            reason = "other programs over the limit"
        lines.append(f"| `{folder.name}` | {reason} | {load} |")
    return [*lines, ""]


def end_check(folder: Path) -> str:
    """Whether anything was lost: the runner's own verdict, or that of `run_record.py`."""
    if (folder / "fault.json").exists():
        fault = read(folder, "fault.json")
        complete = fault["lost"] is not None and not any(fault["lost"].values())
        chain = bool(fault["chain"] and fault["chain"]["valid"])
        return "passed" if complete and fault["invoices_missing"] == [] and chain else "FAILED"
    return "FAILED" if read(folder, "end_check.json")["problems"] else "passed"


def outside(folder: Path) -> str:
    load = read(folder, "environment.json").get("outside_load")
    if load is None or "mean_pct" not in load:
        return NOT_RECORDED
    return f"{load['mean_pct']:.0f} / {load['busiest_window_pct']:.0f}"


def build(results: Path, date: str) -> str:
    lines = [
        "# Comparison of M-sync, M-async and MS",
        "",
        "Built by `loadtests/compare_results.py` from the folders listed at the end. Do not edit.",
        "",
    ]
    lines += speed_section(speed_runs(results, date))
    lines += lag_section(results, date) + fault_section(results, date) + sources(results, date)
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("date", help="the start of the folders' names, e.g. 20261223")
    parser.add_argument("--results", type=Path, default=RESULTS)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    print(build(args.results, args.date))
    return 0


if __name__ == "__main__":
    sys.exit(main())
