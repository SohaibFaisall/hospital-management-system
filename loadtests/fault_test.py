"""Stop one service under a steady load, start it again, and report what failed and what was
lost.

    python loadtests/prepare_stack.py --version ms
    python loadtests/fault_test.py --version ms --service patients

The load is locustfile.py's traffic at 50 staff: 60 s healthy, 60 s with the service stopped
(`docker compose stop`: a clean shutdown, not a crash), then 120 s after it is back. The
service is started again however the run ends.

Phases come from the host's clock at the moments the service really was stopped and started,
the same clock that times Locust's requests. A request belongs to a phase only if its whole
span, from sending to answer, fits in it: `healthy` ends when the stop is issued, `down` runs
from the stop's return to the start being issued, `recovery` begins when the service answers
its health check (a worker: when its container runs). A request that overlaps a stop is
counted under `stopping`, else one that overlaps a start under `starting`; none is left out.

After the load stops, the run waits for the backlog, then compares the ids of every outbox
event with the audit log, checks that every discharged admission has exactly one invoice,
verifies the hash chain and reads the dead-letter queues. Anything lost, or a check that
could not be made, is told at the top of `fault_<service>.md`, and the exit code is 1.
Results go to loadtests/results/<timestamp>-fault-<version>-<service>/.
"""

import argparse
import contextlib
import csv
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import lag_probe
import pika
import psycopg
import stack
from pika.exceptions import AMQPError
from prepare_stack import BROKER_URL
from run_baseline import LOCUSTFILE, REQUEST_LOG, check_locust
from tokens import TOKENS

from hms.shared import topology

ROOT = Path(__file__).resolve().parent
USERS = 50
HEALTHY_SECONDS, DOWN_SECONDS, RECOVERY_SECONDS = 60.0, 60.0, 120.0
TRAFFIC_TIMEOUT_SECONDS = 180.0  # Locust prepares its ward before the first request
BACK_TIMEOUT_SECONDS = 180.0
DRAIN_LIMIT_SECONDS = 600.0
VERIFY_TIMEOUT_SECONDS = 900.0
START_ATTEMPTS = 5
# Longer than the 30 s stop grace period, looked at every 2 s: for a stop that may go on.
STAYS_UP_LOOKS = 18
SAMPLE_SECONDS = 1.0

# What each version has that can be stopped on its own. Never db, keycloak or rabbitmq (the
# experiment is about the application), nor a gateway or the monolith (everything stops).
FAULT_SERVICES = {
    "m-sync": (),
    "m-async": ("audit-worker",),
    "ms": (*stack.SERVICES, "billing-worker", "ms-audit-worker"),
}
PHASES = ("healthy", "stopping", "down", "starting", "recovery")
QUEUES = tuple(queue.name for queue in topology.QUEUES)
DEAD_QUEUES = (*(queue.dead_name for queue in topology.QUEUES), topology.UNROUTED_QUEUE)


def check_service(version: str, service: str) -> None:
    allowed = FAULT_SERVICES[version]
    if service not in allowed:
        listed = ", ".join(allowed) if allowed else "nothing: it is one process"
        raise ValueError(f"For {version} this test stops only {listed}; not {service!r}")


# --- phases ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Timeline:
    """Host clock, seconds since the epoch."""

    traffic_start: float
    stop_issued: float
    stopped: float
    start_issued: float
    back: float
    end: float

    def durations(self) -> dict[str, float]:
        marks = (
            self.traffic_start, self.stop_issued, self.stopped,
            self.start_issued, self.back, self.end,
        )  # fmt: skip
        return {phase: marks[i + 1] - marks[i] for i, phase in enumerate(PHASES)}


def phase_of(start: float, end: float, times: Timeline) -> str:
    if end <= times.stop_issued:
        return "healthy"
    if start < times.stopped:
        return "stopping"
    if end <= times.start_issued:
        return "down"
    if start < times.back:
        return "starting"
    return "recovery"


@dataclass(frozen=True)
class Request:
    start: float
    end: float
    name: str
    status: int  # 0: no response
    failed: bool


def parse_requests(lines: Iterable[str]) -> list[Request]:
    """request_log.py's CSV."""
    return [
        Request(
            float(row["start"]),
            float(row["start"]) + float(row["response_time_ms"]) / 1000,
            row["name"],
            int(row["status"]),
            row["failed"] == "1",
        )
        for row in csv.DictReader(lines)
    ]


def read_requests(path: Path) -> list[Request]:
    with path.open(newline="", encoding="utf-8") as file:
        return parse_requests(file)


@dataclass
class Cell:
    requests: int = 0
    failures: int = 0
    by_status: Counter = field(default_factory=Counter)  # of the failures


def phase_table(requests: list[Request], times: Timeline) -> dict[str, dict[str, Cell]]:
    table: dict[str, dict[str, Cell]] = {}
    for request in requests:
        cells = table.setdefault(request.name, {phase: Cell() for phase in PHASES})
        cell = cells[phase_of(request.start, request.end, times)]
        cell.requests += 1
        if request.failed:
            cell.failures += 1
            cell.by_status[request.status] += 1
    return table


def locust_differences(requests: list[Request], locust: dict[str, tuple[int, int]]) -> list[str]:
    """The log against Locust's own totals per endpoint: (requests, failures)."""
    logged: dict[str, list[int]] = {}
    for request in requests:
        counted = logged.setdefault(request.name, [0, 0])
        counted[0] += 1
        counted[1] += request.failed
    differences = []
    for name in sorted(set(logged) | set(locust)):
        theirs, ours = locust.get(name, (0, 0)), tuple(logged.get(name, (0, 0)))
        if theirs != ours:
            differences.append(
                f"{name}: Locust counted {theirs[0]} requests and {theirs[1]} failures, "
                f"the log {ours[0]} and {ours[1]}"
            )
    return differences


def locust_totals(path: Path) -> dict[str, tuple[int, int]]:
    with path.open(newline="", encoding="utf-8") as file:
        return {
            row["Name"]: (int(row["Request Count"]), int(row["Failure Count"]))
            for row in csv.DictReader(file)
            if row["Name"] != "Aggregated"
        }


# --- what was lost -----------------------------------------------------------------------


def successful_discharges(requests: list[Request]) -> int:
    name = "POST /admissions/{id}/discharge"
    return sum(r.name == name and not r.failed for r in requests)


def compare_events(
    published: dict[str, set[str]], audited: set[str]
) -> tuple[dict[str, list[str]], int]:
    """(per outbox, the events without an audit entry; audit entries of no outbox event)."""
    lost = {db: sorted(ids - audited) for db, ids in published.items() if ids - audited}
    return lost, len(audited - set().union(*published.values()))


def compare_invoices(
    discharged: set[str], invoiced: set[str], issued: list[str]
) -> tuple[list[str], list[str]]:
    """(discharged admissions without an invoice or its InvoiceIssued event; admissions with
    more than one). `issued` is the admission of each InvoiceIssued event."""
    times = Counter(issued)
    missing = sorted(a for a in discharged if a not in invoiced or not times[a])
    return missing, sorted(a for a, n in times.items() if n > 1)


def discharged_admissions(db: Callable[..., list[tuple]], database: str) -> set[Any]:
    return {r[0] for r in db(database, "SELECT id FROM admissions WHERE status = 'discharged'")}


def end_checks(version: str, host: str) -> dict[str, Any]:
    databases = stack.databases(version)
    db = stack.Postgres()
    found: dict[str, Any] = {
        "published": 0, "audit_rows": 0, "lost": None, "unexpected_audit_entries": None,
        "discharged": 0,
        "invoices_missing": None, "invoices_repeated": None, "chain": None, "dead_letters": None,
    }  # fmt: skip
    try:
        with contextlib.suppress(psycopg.Error):
            # Outboxes first: the audit log may only have more by the time it is read.
            published = {
                name: {r[0] for r in db(name, "SELECT event_id FROM outbox")}
                for name in databases.outbox
            }
            audited = {r[0] for r in db(databases.audit, "SELECT event_id FROM audit_log")}
            found["published"] = sum(map(len, published.values()))
            found["audit_rows"] = len(audited)  # event ids are unique
            found["lost"], found["unexpected_audit_entries"] = compare_events(published, audited)
        with contextlib.suppress(psycopg.Error):
            discharged = discharged_admissions(db, databases.admissions)
            invoiced = {
                r[0]
                for r in db(
                    databases.billing,
                    "SELECT admission_id FROM billing_accounts WHERE invoiced_at IS NOT NULL",
                )
            }
            billing_outbox = "hms_billing" if version == "ms" else "hms_mono"
            issued = [
                r[0]
                for r in db(
                    billing_outbox,
                    "SELECT convert_from(body, 'UTF8')::json -> 'payload' ->> 'admission_id' "
                    "FROM outbox WHERE routing_key LIKE '%.InvoiceIssued'",
                )
            ]
            found["discharged"] = len(discharged)
            found["invoices_missing"], found["invoices_repeated"] = compare_invoices(
                discharged, invoiced, issued
            )
    finally:
        db.close()
    with contextlib.suppress(httpx.HTTPError, ValueError, KeyError):
        response = httpx.get(
            f"{host}/audit/verify",
            headers=TOKENS.header("auditor"),
            timeout=VERIFY_TIMEOUT_SECONDS,
            trust_env=False,
        )
        response.raise_for_status()
        found["chain"] = response.json()
    broker = Broker()
    found["dead_letters"] = broker.depths(DEAD_QUEUES)
    broker.close()
    return found


# --- watching ----------------------------------------------------------------------------


class Broker:
    """Messages waiting in queues (ready ones: not those a consumer holds unacknowledged)."""

    def __init__(self) -> None:
        self._connection = None
        self._channel = None

    def depths(self, queues: Iterable[str]) -> dict[str, int] | None:
        try:
            if self._channel is None or not self._channel.is_open:
                self.close()
                self._connection = pika.BlockingConnection(pika.URLParameters(BROKER_URL))
                self._channel = self._connection.channel()
            return {
                name: self._channel.queue_declare(name, passive=True).method.message_count
                for name in queues
            }
        except (AMQPError, OSError):
            self.close()
            return None

    def close(self) -> None:
        connection, self._connection, self._channel = self._connection, None, None
        if connection is not None:
            with contextlib.suppress(AMQPError, OSError):
                connection.close()


class Monitor(threading.Thread):
    """Each second: unsent outbox rows and queue depths. Once the service is back, also how
    long until every event written before then has its audit entry and, where Billing works
    from the broker, has been billed."""

    def __init__(self, version: str) -> None:
        super().__init__(daemon=True)
        self.databases = stack.databases(version)
        self.series: list[dict[str, Any]] = []
        self.sample_errors = 0
        self.drain_after_back_s: float | None = None
        self.drained_at: float | None = None  # host clock
        self._back: datetime | None = None
        self._halt = threading.Event()
        self._db = stack.Postgres()
        self._events = lag_probe.Backlog(self.databases, self._db)
        self._events.mark()

    def back(self) -> None:
        """The service is back: from now, follow the events written before this moment."""
        db = stack.Postgres()  # its own connection: this is not the monitor's thread
        self._back = db.now()
        db.close()

    def run(self) -> None:
        broker, clear_since = Broker(), None
        while not self._halt.is_set():
            started = time.monotonic()
            try:
                row: dict[str, Any] = {"t": time.time()}
                unsent = 0
                for name in self.databases.outbox:
                    unsent += self._db(name, "SELECT count(*) FROM outbox WHERE sent_at IS NULL")[
                        0
                    ][0]
                row["unsent"] = unsent
                depths = broker.depths(QUEUES)
                if depths is None:
                    self.sample_errors += 1
                else:
                    row |= depths
                self.series.append(row)
                if self._back is not None and self.drained_at is None:
                    state = self._events.poll(before=self._back)
                    if not state.clear:
                        clear_since = None
                    elif clear_since is None:
                        clear_since = state.db_time, time.time()
                    else:  # clear twice running
                        self.drain_after_back_s = (clear_since[0] - self._back).total_seconds()
                        self.drained_at = clear_since[1]
            except (psycopg.Error, OSError):
                self.sample_errors += 1
            self._halt.wait(max(0.0, SAMPLE_SECONDS - (time.monotonic() - started)))
        broker.close()

    def halt(self) -> None:
        self._halt.set()
        if self.is_alive():
            self.join(timeout=60)


# --- the fault ---------------------------------------------------------------------------


@contextlib.contextmanager
def stopped(version: str, service: str, marks: dict[str, float]) -> Iterator[None]:
    """Stop the service for the block and start it again however the block ends, noting
    when (host clock). No interrupt reaches the restart."""
    check_service(version, service)
    try:
        marks["stop_issued"] = time.time()
        stack.compose("--profile", version, "stop", service)
        marks["stopped"] = time.time()
        if service in stack.running_services():
            raise stack.StackError(f"{service} is still running after `docker compose stop`")
        yield
    finally:
        with uninterrupted():
            start_again(version, service, marks)


@contextlib.contextmanager
def uninterrupted() -> Iterator[None]:
    """Ignore Ctrl+C, Ctrl+Break and termination, where the platform has them."""
    previous = {
        getattr(signal, name): signal.signal(getattr(signal, name), signal.SIG_IGN)
        for name in ("SIGINT", "SIGTERM", "SIGBREAK")
        if hasattr(signal, name)
    }
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def start_again(version: str, service: str, marks: dict[str, float]) -> None:
    stop_over = "stopped" in marks
    if not stop_over:
        # The stop was interrupted or gave up, but the container may still be shutting down,
        # and a `start` would do nothing to it. Another `stop` waits for the end.
        print(f"--- the stop of {service} did not finish; letting it finish", flush=True)
        with contextlib.suppress(stack.StackError):
            stack.compose("--profile", version, "stop", service)
            stop_over = True
    failure = None
    for attempt in range(START_ATTEMPTS):
        if attempt:
            time.sleep(2)
        try:
            marks["start_issued"] = time.time()
            stack.compose("--profile", version, "start", service)
            if service in stack.running_services() and (stop_over or stays_up(service)):
                return
        except stack.StackError as error:
            failure = error
    print(
        f"!!! {service} is NOT running. Start it by hand:\n"
        f"    docker compose --profile {version} start {service}",
        file=sys.stderr,
        flush=True,
    )
    raise stack.StackError(f"{service} is not running after {START_ATTEMPTS} starts") from failure


def stays_up(service: str) -> bool:
    """A container still shutting down is listed as running: watch until it cannot be."""
    for _ in range(STAYS_UP_LOOKS):
        time.sleep(2)
        if service not in stack.running_services():
            return False
    return True


def wait_until_back(service: str, host: str, timeout: float = BACK_TIMEOUT_SECONDS) -> bool:
    """An API answers its health check through the gateway; a worker has no port, so its
    container running is all that can be seen."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if service in stack.SERVICES:
            with contextlib.suppress(httpx.HTTPError):
                url = f"{host}/health/{service}"
                if httpx.get(url, timeout=3, trust_env=False).status_code == 200:
                    return True
        elif service in stack.running_services():
            return True
        time.sleep(0.5)
    return False


# --- the report --------------------------------------------------------------------------


def problems(result: dict[str, Any]) -> list[str]:
    """Everything lost, and every check that could not be made. Empty: the run passed."""
    found = list(result["other_problems"])
    if result["lost"] is None:
        found.append("outbox events could not be compared with the audit log")
    elif result["lost"]:
        count = sum(map(len, result["lost"].values()))
        first = ", ".join(i for ids in result["lost"].values() for i in ids[:3])
        found.append(f"{count} events have no audit entry (for example {first})")
    # A check that compared nothing, or not everything, has not passed.
    if result["lost"] is not None:
        if not result["published"]:
            found.append("there were no events in any outbox, so nothing was compared")
        # Every version this test runs writes an audit entry only for an outbox event.
        if result["unexpected_audit_entries"]:
            found.append(f"{result['unexpected_audit_entries']} audit entries have no outbox event")
    if result["invoices_missing"] is not None:
        if not result["discharged"]:
            found.append("there was no discharged admission, so no invoice was checked")
        in_this_run = result["discharged"] - result["discharged_before"]
        if in_this_run < result["locust_discharges"]:
            found.append(
                f"in this run the database gained {in_this_run} discharged admissions, fewer "
                f"than the {result['locust_discharges']} discharges Locust saw succeed"
            )
    if result["invoices_missing"] is None:
        found.append("invoices could not be checked")
    else:
        if result["invoices_missing"]:
            found.append(
                f"{len(result['invoices_missing'])} discharged admissions have no invoice "
                f"(for example {', '.join(result['invoices_missing'][:3])})"
            )
        if result["invoices_repeated"]:
            found.append(
                f"{len(result['invoices_repeated'])} admissions have more than one invoice"
            )
    chain = result["chain"]
    if chain is None:
        found.append("the audit hash chain could not be verified")
    elif not chain["valid"]:
        found.append(f"the audit hash chain is broken at entry {chain['first_invalid_entry_id']}")
    elif result["lost"] is not None and chain.get("entries_checked") != result["audit_rows"]:
        found.append(
            f"the chain check checked {chain.get('entries_checked')} entries, not the "
            f"{result['audit_rows']} in the audit log"
        )
    if result["dead_letters"] is None:
        found.append("the dead-letter queues could not be read")
    else:
        found += [f"{n} messages in {q}" for q, n in result["dead_letters"].items() if n]
    drain = result["final_drain"]
    if not drain.complete:
        found.append(
            f"the backlog did not drain after the load stopped ({drain.unaudited} events "
            f"unaudited, {drain.unbilled} unbilled"
            + ("; these may be out of date, the last polls failed)" if drain.stale else ")")
        )
    found += [f"the request log and Locust disagree: {d}" for d in result["locust_differences"]]
    return found


def _status(code: int) -> str:
    return "no response" if code == 0 else str(code)


def build_report(result: dict[str, Any]) -> str:
    version, service, times = result["version"], result["service"], result["times"]
    failed = problems(result)
    verdict = (
        "**PASSED**: nothing was lost, and every check ran."
        if not failed
        else "**FAILED**:\n\n" + "\n".join(f"- {p}" for p in failed)
    )
    lines = [
        f"# Fault isolation: `{service}` stopped, {version}",
        "",
        verdict,
        "",
        f"- Started: {result['started']}; {result['users']} simulated staff",
        *stack.describe_stack({"version": version, **result["stack"]}),
        "",
        "## Phases",
        "",
        "| Phase | Seconds |",
        "|---|---:|",
    ]
    lines += [f"| {phase} | {seconds:.1f} |" for phase, seconds in times.durations().items()]
    lines += [
        "",
        "`stopping` and `starting` are the changes themselves (`docker compose stop`; start "
        "until healthy). A request is in `healthy`, `down` or `recovery` only if its whole "
        "span fits there; one that overlaps the stop is under `stopping`, else one that "
        "overlaps the start under `starting`.",
        "",
        "## Requests / failures per endpoint",
        "",
        "| Endpoint | " + " | ".join(PHASES) + " |",
        "|---|" + "---:|" * len(PHASES),
    ]
    table = phase_table(result["requests"], times)
    for name, cells in sorted(table.items()):
        counted = " | ".join(f"{cells[p].requests} / {cells[p].failures}" for p in PHASES)
        lines.append(f"| `{name}` | {counted} |")
    lines += [
        "",
        "## Failures by status code",
        "",
        "502 is the gateway finding no service; 503 is a service refusing; 504 is the gateway "
        "giving up waiting for one.",
        "",
        "| Endpoint | " + " | ".join(PHASES) + " |",
        "|---|" + "---|" * len(PHASES),
    ]
    for name, cells in sorted(table.items()):
        if any(cells[p].failures for p in PHASES):
            split = " | ".join(
                ", ".join(f"{_status(c)}: {n}" for c, n in sorted(cells[p].by_status.items()))
                or "—"
                for p in PHASES
            )
            lines.append(f"| `{name}` | {split} |")

    lines += ["", "## Backlog", ""]
    drain = result["drain_after_back_s"]
    if drain is None:
        lines.append(
            "Events written before the service was back were **not** all processed while the "
            "backlog was watched."
        )
    else:
        when = "under load" if result["drained_under_load"] else "only after the load had stopped"
        lines.append(
            f"Every event written before the service was back had its audit entry (and in the "
            f"microservices had been billed) {drain:.1f} s after it was back, {when} "
            f"(looked for once every {SAMPLE_SECONDS:g} s)."
        )
    final = result["final_drain"]
    if final.complete:
        lines.append(
            f"After the load stopped, everything had drained within {final.seconds:.1f} s."
        )
    lines += [
        f"{result['sample_errors']} samples could not be read in full.",
        "",
        "Unsent outbox rows (all services together) and messages ready in each queue, every "
        "5 s and at the peak; the full series, one a second, is in `backlog.csv`.",
        "",
        "| s | Phase | Unsent | " + " | ".join(QUEUES) + " |",
        "|---:|---|---:|" + "---:|" * len(QUEUES),
    ]
    series = result["series"]

    def size(row: dict) -> int:
        return row.get("unsent", 0) + sum(row.get(q, 0) for q in QUEUES)

    peak = max(series, key=size, default=None)
    for index, row in enumerate(series):
        if index % 5 == 0 or row is peak:
            queued = " | ".join(str(row.get(q, "—")) for q in QUEUES)
            lines.append(
                f"| {row['t'] - times.traffic_start:.0f} | "
                f"{phase_of(row['t'], row['t'], times)} | {row.get('unsent', '—')} | {queued} |"
            )

    lines += [
        "",
        "## End check",
        "",
        f"- Outbox events: {result['published']}; without an audit entry: "
        f"{'unknown' if result['lost'] is None else sum(map(len, result['lost'].values()))}; "
        f"audit entries of no outbox event: {result['unexpected_audit_entries']}",
        f"- Discharged admissions: {_discharged(result)} (Locust saw "
        f"{result['locust_discharges']} discharges succeed); without an invoice: "
        f"{_count(result['invoices_missing'])}; with more than one: "
        f"{_count(result['invoices_repeated'])}",
        f"- Hash chain: {_chain(result['chain'])}",
        f"- Dead-letter queues: {_depths(result['dead_letters'])}",
        "",
        "## Not measured",
        "",
        "- A crash or kill: the service was shut down cleanly, finishing what it was doing.",
        "- Failure of PostgreSQL, Keycloak, RabbitMQ or the gateway.",
        "- Audit and invoice lag during the fault, and container CPU and memory.",
        "- Latency per phase (the times of every request are in `requests.csv`).",
        "- Messages a consumer held unacknowledged are not in the queue depths.",
        "- One run of one fault: no repetition, so no variation is known.",
        "- M-sync has nothing that can be stopped by itself: it is one failure domain.",
        "",
    ]
    return "\n".join(lines)


def _count(items: list | None) -> str:
    return "unknown" if items is None else str(len(items))


def _discharged(result: dict[str, Any]) -> str:
    if result["invoices_missing"] is None:  # the end queries failed: there is no count
        return "unknown"
    total = result["discharged"]
    return f"{total}, of which {total - result['discharged_before']} in this run"


def _chain(chain: dict | None) -> str:
    if chain is None:
        return "not verified"
    state = "valid" if chain["valid"] else "BROKEN"
    return f"{state}, {chain.get('entries_checked')} entries checked"


def _depths(depths: dict | None) -> str:
    if depths is None:
        return "not read"
    return ", ".join(f"`{q}` {n}" for q, n in depths.items())


# --- the run -----------------------------------------------------------------------------


def wait_for(until: float, locust: subprocess.Popen) -> None:
    while time.time() < until:
        if locust.poll() is not None:
            raise SystemExit(f"Locust ended early with code {locust.returncode}")
        time.sleep(min(0.5, max(0.0, until - time.time())))


def run(args: argparse.Namespace, out: Path) -> dict[str, Any]:
    host, version, service = args.host.rstrip("/"), args.version, args.service
    info = stack.stack_info(version)
    stack.warn_if_not_a_commit(info)
    started = datetime.now().isoformat(timespec="seconds")
    marker, stop_file, log = out / "traffic", out / "stop", out / "requests.csv"
    prefix = out / "locust"
    total = HEALTHY_SECONDS + DOWN_SECONDS + RECOVERY_SECONDS
    environment = dict(os.environ) | {
        "LOADTEST_TRAFFIC_MARKER": str(marker),
        "LOADTEST_REQUEST_LOG": str(log),
        "LOADTEST_STOP_FILE": str(stop_file),
    }
    other: list[str] = []
    monitor = Monitor(version)
    db = stack.Postgres()
    everything = lag_probe.Backlog(stack.databases(version), db)
    everything.mark()
    admissions = stack.databases(version).admissions
    discharged_before = len(discharged_admissions(db, admissions))
    locust = subprocess.Popen(
        [
            sys.executable, "-m", "locust", "-f", f"{LOCUSTFILE},{REQUEST_LOG}",
            "--host", host, "--headless",
            "--users", str(args.users), "--spawn-rate", str(args.users),
            "--run-time", f"{total + 900:.0f}s",  # a backstop: the stop file ends the run
            "--csv", str(prefix), "--only-summary", "--loglevel", "WARNING",
        ],
        env=environment,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        start_new_session=os.name == "posix",
    )  # fmt: skip
    marks: dict[str, float] = {}
    try:
        deadline = time.time() + TRAFFIC_TIMEOUT_SECONDS
        while not marker.exists():
            if locust.poll() is not None or time.time() > deadline:
                raise SystemExit("Locust sent no request: its messages are above.")
            time.sleep(0.2)
        traffic_start = float(marker.read_text(encoding="utf-8"))
        monitor.start()
        print(f"--- healthy for {HEALTHY_SECONDS:.0f} s", flush=True)
        wait_for(traffic_start + HEALTHY_SECONDS, locust)
        print(f"--- stopping {service}", flush=True)
        with stopped(version, service, marks):
            print(f"--- {service} is down for {DOWN_SECONDS:.0f} s", flush=True)
            wait_for(marks["stopped"] + DOWN_SECONDS, locust)
            print(f"--- starting {service}", flush=True)
        if not wait_until_back(service, host):
            other.append(f"{service} did not come back within {BACK_TIMEOUT_SECONDS:.0f} s")
        marks["back"] = time.time()
        monitor.back()
        print(f"--- {service} is back; {RECOVERY_SECONDS:.0f} s of recovery", flush=True)
        wait_for(marks["back"] + RECOVERY_SECONDS, locust)
        stop_file.touch()
        end = time.time()
        locust.wait(timeout=180)
        check_locust(locust.returncode, prefix)
        print("--- waiting for the backlog to drain", flush=True)
        final = lag_probe.wait_for_drain(everything.poll, db.now(), args.drain_limit)
        # Let the monitor finish timing, if the backlog outlasted the load.
        deadline = time.monotonic() + 5
        while monitor.drained_at is None and final.complete and time.monotonic() < deadline:
            time.sleep(0.5)
    finally:
        if locust.poll() is None:
            locust.kill()
        monitor.halt()
        db.close()
    print("--- checking what was lost", flush=True)
    requests = read_requests(log)
    times = Timeline(traffic_start=traffic_start, end=end, **marks)
    result = {
        "version": version,
        "service": service,
        "users": args.users,
        "started": started,
        "stack": info,
        "times": times,
        "requests": requests,
        "series": monitor.series,
        "sample_errors": monitor.sample_errors,
        "drain_after_back_s": monitor.drain_after_back_s,
        "drained_under_load": monitor.drained_at is not None and monitor.drained_at <= end,
        "final_drain": final,
        "locust_differences": locust_differences(
            requests, locust_totals(prefix.with_name("locust_stats.csv"))
        ),
        "other_problems": other,
        "locust_discharges": successful_discharges(requests),
        "discharged_before": discharged_before,
        **end_checks(version, host),
    }
    for stale in (marker, marker.with_name("traffic.stopped"), stop_file):
        stale.unlink(missing_ok=True)
    return result


def asdict_cell(cell: Cell) -> dict[str, Any]:
    # Not dataclasses.asdict: it rebuilds a Counter from its (key, count) pairs.
    return {
        "requests": cell.requests,
        "failures": cell.failures,
        "by_status": dict(cell.by_status),
    }


def write_results(out: Path, result: dict[str, Any]) -> None:
    (out / f"fault_{result['service']}.md").write_text(build_report(result), encoding="utf-8")
    with (out / "backlog.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, ("t", "unsent", *QUEUES))
        writer.writeheader()
        writer.writerows(result["series"])
    saved = {k: v for k, v in result.items() if k not in ("requests", "series")}
    saved |= {
        "times": asdict(result["times"]),
        "final_drain": asdict(result["final_drain"]),
        "problems": problems(result),
        "phases": {
            name: {phase: asdict_cell(cell) for phase, cell in cells.items()}
            for name, cells in phase_table(result["requests"], result["times"]).items()
        },
    }
    (out / "fault.json").write_text(json.dumps(saved, indent=2), encoding="utf-8")


def interrupt(*_: object) -> None:
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", required=True, choices=stack.VERSIONS)
    parser.add_argument("--service", required=True, help="the one to stop")
    parser.add_argument("--host", default=f"http://{stack.GATEWAY_ADDRESS}")
    parser.add_argument("--users", type=int, default=USERS)
    parser.add_argument("--drain-limit", type=float, default=DRAIN_LIMIT_SECONDS)
    args = parser.parse_args()
    try:
        check_service(args.version, args.service)
    except ValueError as error:
        parser.error(str(error))
    problem = stack.mismatch(
        stack.Config(args.host.rstrip("/"), args.version),
        stack.running_services(),
        url_name="--host",
        version_name="--version",
    )
    if problem:
        raise SystemExit(problem)
    logging.getLogger("pika").setLevel(logging.CRITICAL)
    for name in ("SIGTERM", "SIGBREAK"):  # end like Ctrl+C: the service is started again
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), interrupt)

    name = f"{datetime.now():%Y%m%d-%H%M%S}-fault-{args.version}-{args.service}"
    out = ROOT / "results" / name
    out.mkdir(parents=True)
    result = run(args, out)
    write_results(out, result)
    failed = problems(result)
    for problem in failed:
        print(f"!!! {problem}", flush=True)
    print(f"Report: {out / f'fault_{args.service}.md'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
