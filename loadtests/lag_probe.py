"""How long after the response the audit entry and the invoice exist.

Used by `run_baseline.py --lag-probe`, for one step at a time.

Audit lag is `recorded_at - occurred_at` of every audit entry whose event happened during the
step: the event's time is taken by the container that handled the request and the entry's by
the one that chained it, and all containers run on Docker's one clock. The step's limits are
read from PostgreSQL's clock, which is that clock too. `recorded_at` is taken as the entry is
written, just before its transaction commits. In M-sync both times fall inside the request.
The slowest entries are the ones that have not arrived when the step ends, so the step is not
read until every event written since it began has its entry (and, for the microservices,
until Billing has handled every admission event): the drain. A drain that runs out of time
is reported, and the percentiles are marked incomplete.

Invoice lag is measured from the host: a probe with its own ward, bed and patient admits and
discharges them on a fixed schedule, one slot every `PROBE_INTERVAL_SECONDS` while Locust's
traffic runs, whether or not earlier invoices have arrived: waiting for each would sample slow
periods less often than fast ones. A second thread follows every discharge still waiting with
one billing account query every `POLL_SECONDS` (none while nothing waits), and times from
the discharge response until the query shows that admission's invoice, on a monotonic clock:
a value is high by at most one poll interval and one query. Every discharge ends as a sample
or a timeout, and every other attempt as a failure. A slot that passes while the system is
still busy with the one before is missed, and a step with a missed slot is incomplete. The
probe adds load of its own, more the longer invoices take; its measured rate is reported.

Percentiles are nearest-rank: the pN of n samples is the ceil(n * N / 100)th smallest, so
every value reported was observed. Of one sample all are that sample; of none there are none.
"""

import math
import random
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import psycopg
import stack
from tokens import TOKENS

from hms.shared import topology

PROBE_INTERVAL_SECONDS = 2.0
POLL_SECONDS = 0.1
IDLE_SECONDS = 0.02  # how soon the poller sees a new discharge when none was waiting
ACCOUNTS_LIMIT = 100  # newest first: more than can be waiting within the timeout
# A slot that fell due less than this before the end of the traffic was seen is not expected.
SLOT_GRACE_SECONDS = 0.25
INVOICE_TIMEOUT_SECONDS = 30.0
REQUEST_TIMEOUT_SECONDS = 10.0
DRAIN_TIMEOUT_SECONDS = 600.0
DRAIN_QUIET_SECONDS = 3.0
DRAIN_INTERVAL_SECONDS = 0.5
# Outbox ids are not committed strictly in order, so each poll looks this far back again.
ID_OVERLAP = 1000
# No vowel and no "l": the load test finds its patients by searching for pairs such as "an"
# and "ll", and must never put the probe's patient in one of its own beds.
NAME_LETTERS = "bcdfghjkmpqvwxz"


def percentiles(samples: list[float]) -> dict[str, float]:
    """p50, p95 and max by the nearest-rank method; empty for no samples."""
    if not samples:
        return {}
    ordered = sorted(samples)

    def rank(percent: int) -> float:
        return ordered[math.ceil(len(ordered) * percent / 100) - 1]

    return {"p50": rank(50), "p95": rank(95), "max": ordered[-1]}


def seconds_percentiles(samples: list[float]) -> dict[str, float]:
    return {f"{name}_s": value for name, value in percentiles(samples).items()}


# --- the backlog -------------------------------------------------------------------------


@dataclass(frozen=True)
class State:
    """What is still to happen for the events written since the backlog was marked."""

    db_time: datetime
    events: int  # outbox events seen so far
    unaudited: int
    unbilled: int  # admission events Billing has not handled (microservices only)
    audit_max: int  # the newest audit entry: moves while anything is still being chained

    @property
    def clear(self) -> bool:
        return not self.unaudited and not self.unbilled


class Backlog:
    """Follows the outbox events written after `mark()` until each has its audit entry, and
    each admission event sent to Billing is in Billing's inbox. By event id, not by count."""

    def __init__(self, databases: stack.Databases, query: Callable[..., list[tuple]]) -> None:
        self.databases = databases
        self.query = query
        self._marked: dict[str, int] = {}
        self._newest: dict[str, int] = {}
        self._seen: set[str] = set()
        self._unaudited: set[str] = set()
        self._unbilled: set[str] = set()

    def mark(self) -> None:
        for database in self.databases.outbox:
            newest = self.query(database, "SELECT coalesce(max(id), 0) FROM outbox")[0][0]
            self._marked[database] = self._newest[database] = newest
        self._seen, self._unaudited, self._unbilled = set(), set(), set()

    def poll(self, before: datetime | None = None) -> State:
        """`before`: only follow events written before that moment (naive UTC)."""
        for database in self.databases.outbox:
            floor = max(self._marked[database], self._newest[database] - ID_OVERLAP)
            sql = "SELECT id, event_id, routing_key FROM outbox WHERE id > %s"
            params: tuple[Any, ...] = (floor,)
            if before is not None:
                sql += " AND created_at AT TIME ZONE 'UTC' < %s"
                params += (before,)
            for row_id, event_id, routing_key in self.query(database, sql, params):
                self._newest[database] = max(self._newest[database], row_id)
                if event_id in self._seen:
                    continue
                self._seen.add(event_id)
                self._unaudited.add(event_id)
                if (
                    self.databases.billing_from_broker
                    and routing_key in topology.BILLING_QUEUE.bindings
                ):
                    self._unbilled.add(event_id)
        self._settle(self._unaudited, self.databases.audit, "audit_log")
        self._settle(self._unbilled, self.databases.billing, "billing_processed_events")
        audit = self.databases.audit
        return State(
            db_time=self.query(audit, "SELECT clock_timestamp() AT TIME ZONE 'UTC'")[0][0],
            events=len(self._seen),
            unaudited=len(self._unaudited),
            unbilled=len(self._unbilled),
            audit_max=self.query(audit, "SELECT coalesce(max(id), 0) FROM audit_log")[0][0],
        )

    def _settle(self, pending: set[str], database: str, table: str) -> None:
        if pending:
            sql = f"SELECT event_id FROM {table} WHERE event_id = ANY(%s)"
            pending.difference_update(row[0] for row in self.query(database, sql, (list(pending),)))


@dataclass(frozen=True)
class Drain:
    seconds: float | None  # None: it did not drain within the time limit
    unaudited: int | None  # None: the databases could never be read
    unbilled: int | None
    errors: int
    stale: bool = False  # the last polls failed: the counts are from before

    @property
    def complete(self) -> bool:
        return self.seconds is not None


def wait_for_drain(
    poll: Callable[[], State],
    since: datetime,
    timeout: float = DRAIN_TIMEOUT_SECONDS,
    *,
    quiet: float = DRAIN_QUIET_SECONDS,
    interval: float = DRAIN_INTERVAL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Any] = time.sleep,
) -> Drain:
    """Poll until nothing is pending and nothing new has appeared for `quiet` seconds. The
    drain time runs from `since` (PostgreSQL's clock) to when it first looked clear."""
    deadline = clock() + timeout
    first: State | None = None
    first_at = 0.0
    last: State | None = None
    errors = 0
    stale = False
    while True:
        try:
            last = poll()
        except (psycopg.Error, OSError):
            errors += 1
            stale = True
            first = None
        else:
            stale = False
            if not last.clear:
                first = None
            elif first is None or (first.events, first.audit_max) != (last.events, last.audit_max):
                first, first_at = last, clock()
            elif clock() - first_at >= quiet:
                return Drain((first.db_time - since).total_seconds(), 0, 0, errors)
        if clock() >= deadline:
            return Drain(
                None,
                last.unaudited if last else None,
                last.unbilled if last else None,
                errors,
                stale,
            )
        sleep(interval)


# --- audit lag ---------------------------------------------------------------------------


def audit_lag_sql(start: datetime, end: datetime) -> str:
    return (
        "SELECT extract(epoch FROM recorded_at - occurred_at) FROM audit_log "
        f"WHERE occurred_at BETWEEN '{start.isoformat()}' AND '{end.isoformat()}'"
    )


def audit_lag_result(samples: list[float], drain: Drain) -> dict[str, Any]:
    return {
        "events": len(samples),
        "missing": drain.unaudited,
        "missing_billing": drain.unbilled,
        "complete": drain.complete,
        "drain_seconds": drain.seconds,
        **({"missing_stale": True} if drain.stale else {}),
        **seconds_percentiles(samples),
    }


# --- invoice lag -------------------------------------------------------------------------


class ProbeFailed(Exception):
    pass


Api = Callable[..., httpx.Response]  # (role, method, path, **request arguments)


def gateway_api(client: httpx.Client) -> Api:
    def send(role: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        return client.request(method, path, headers=TOKENS.header(role), **kwargs)

    return send


def start_thread(target: Callable[[], None]) -> Callable[[], None]:
    """Start `target` in a thread and return the call that waits for it."""
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread.join


class InvoiceProbe:
    """Admits and discharges one patient of its own, in its own ward, on a fixed schedule,
    while a second thread waits for the invoices."""

    def __init__(
        self,
        api: Api,
        *,
        interval: float = PROBE_INTERVAL_SECONDS,
        poll: float = POLL_SECONDS,
        timeout: float = INVOICE_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Any] = time.sleep,
        spawn: Callable[[Callable[[], None]], Callable[[], None]] = start_thread,
    ) -> None:
        self.api = api
        self.interval, self.poll, self.timeout = interval, poll, timeout
        self.clock, self.sleep, self.spawn = clock, sleep, spawn
        self.bed_id = self.patient_id = ""
        self._dirty = False  # the last cycle may have left the patient admitted or the bed used
        self._lock = threading.Lock()  # for what both threads touch
        self.reset()

    def reset(self) -> None:
        """Start counting afresh, for the next step."""
        self.lags: list[float] = []
        self.counts: Counter[str] = Counter()
        self._pending: dict[str, float] = {}  # admission: when its discharge was answered
        self._discharging = False
        self.error: str | None = None  # why a thread of the probe died
        self._stopped_at: float | None = None
        self._first: float | None = None
        self._last = 0.0

    def prepare(self) -> None:
        unique = "".join(random.choices(NAME_LETTERS, k=10))
        code = f"LAG{unique[:8].upper()}"
        ward = self._send(
            "admin", "POST", "/wards", 201,
            json={"code": code, "name": code, "ward_type": "general"},
        )  # fmt: skip
        self.bed_id = self._send(
            "admin", "POST", f"/wards/{ward['id']}/beds", 201, json={"label": "P1"}
        )["id"]
        self.patient_id = self._send(
            "receptionist", "POST", "/patients", 201,
            json={
                "given_name": "Qxz",
                "family_name": f"Zz{unique}",
                "birth_date": "1980-01-01",
                "gender": "female",
            },
        )["id"]  # fmt: skip
        self.reset()

    def run(self, traffic: Callable[[], bool], stop: Callable[[], bool]) -> None:
        """A slot every `interval` seconds from when `traffic()` until `stop()`, then wait
        for the invoices still pending, each up to its own timeout."""
        try:
            self._run(traffic, stop)
        except Exception as error:  # a probe that died must not read as a complete one
            self._fail(error)

    def _fail(self, error: Exception) -> None:
        self.error = self.error or f"{type(error).__name__}: {error}"[:200]

    def _run(self, traffic: Callable[[], bool], stop: Callable[[], bool]) -> None:
        while not traffic():
            if stop():
                return
            self.sleep(0.2)
        start = self._first = self.clock()
        self._discharging = True
        join = self.spawn(lambda: self._poll_loop(stop))
        try:
            self._discharge_loop(start, stop)
        finally:
            self._discharging = False
            join()
            self._last = self.clock()
            with self._lock:  # only if the poller died
                self.counts["failed"] += len(self._pending)
                self._pending.clear()
            if self._stopped_at is not None:
                due = self._stopped_at - SLOT_GRACE_SECONDS - start
                self.counts["slots"] = max(self.counts["attempts"], math.ceil(due / self.interval))

    def discharge(self) -> None:
        """Admit and discharge the patient, leave the invoice to the poller, clean the bed."""
        self.counts["attempts"] += 1
        try:
            if self._dirty:
                self.counts["cleanup_needed"] += 1
                self._recover()
            self._dirty = True
            stay = self._send(
                "doctor", "POST", "/admissions", 201,
                json={
                    "patient_id": self.patient_id,
                    "bed_id": self.bed_id,
                    "reason": "Invoice lag probe",
                },
            )["id"]  # fmt: skip
            self._send(
                "doctor", "POST", f"/admissions/{stay}/discharge", 200,
                json={"disposition": "home"},
            )  # fmt: skip
        except (ProbeFailed, httpx.HTTPError, ValueError, KeyError):
            self.counts["failed"] += 1
            return
        with self._lock:
            self._pending[stay] = self.clock()
            self.counts["discharges"] += 1
        self._clean_bed()

    def poll_once(self) -> None:
        """One query for every pending invoice; time those found, give up on the old."""
        invoiced: set[str] = set()
        try:
            accounts = self._send(
                "billing", "GET", "/billing/accounts", 200,
                params={"patient_id": self.patient_id, "limit": ACCOUNTS_LIMIT},
            )  # fmt: skip
            # "paid": a simulated billing clerk may have settled it already.
            invoiced = {a["admission_id"] for a in accounts if a["status"] in ("invoiced", "paid")}
        except (ProbeFailed, httpx.HTTPError, ValueError, KeyError, TypeError):
            self.counts["poll_errors"] += 1
        now = self.clock()
        with self._lock:
            for stay, discharged in list(self._pending.items()):
                if stay in invoiced:
                    self.lags.append(now - discharged)
                elif now - discharged >= self.timeout:
                    self.counts["timed_out"] += 1
                else:
                    continue
                del self._pending[stay]

    def result(self) -> dict[str, Any]:
        counts = self.counts
        active = self._last - self._first if self._first is not None else 0.0
        missed = max(counts["slots"] - counts["attempts"], 0)
        return {
            "slots": counts["slots"],
            "attempts": counts["attempts"],
            "discharges": counts["discharges"],
            "missed": missed,
            "ok": len(self.lags),
            "failed": counts["failed"],
            "timed_out": counts["timed_out"],
            "cleanup_needed": counts["cleanup_needed"],
            "poll_errors": counts["poll_errors"],
            "complete": bool(self.lags)
            and not (self.error or missed or counts["failed"] or counts["timed_out"]),
            "error": self.error,
            "requests": counts["requests"],
            "requests_per_s": round(counts["requests"] / max(active, self.interval), 2),
            "interval_s": self.interval,
            "poll_interval_s": self.poll,
            "timeout_s": self.timeout,
            **seconds_percentiles(self.lags),
        }

    def _stopping(self, stop: Callable[[], bool]) -> bool:
        """Whether the traffic has ended; notes when that was first seen, by either thread."""
        if self._stopped_at is None and stop():
            self._stopped_at = self.clock()
        return self._stopped_at is not None

    def _discharge_loop(self, start: float, stop: Callable[[], bool]) -> None:
        slot = 0
        while not self._stopping(stop):
            due = start + slot * self.interval
            wait = due - self.clock()
            if wait > 1e-6:
                self.sleep(min(0.2, wait))
                continue
            if -wait < self.interval:  # else the whole slot has passed: it is missed
                self.discharge()
            slot += 1

    def _poll_loop(self, stop: Callable[[], bool]) -> None:
        try:
            self._poll_until_done(stop)
        except Exception as error:  # what is still pending is counted as failed
            self._fail(error)

    def _poll_until_done(self, stop: Callable[[], bool]) -> None:
        while True:
            self._stopping(stop)
            discharging = self._discharging  # read before the pending, which it adds to
            with self._lock:
                waiting = bool(self._pending)
            if waiting:
                self.poll_once()
                self.sleep(self.poll)
            elif discharging:
                self.sleep(IDLE_SECONDS)
            else:
                return

    def _send(self, role: str, method: str, path: str, expected: int, **kwargs: Any) -> Any:
        self._count_request()
        response = self.api(role, method, path, **kwargs)
        if response.status_code != expected:
            raise ProbeFailed(f"{method} {path} gave {response.status_code}")
        return response.json()

    def _count_request(self) -> None:
        with self._lock:
            self.counts["requests"] += 1

    def _clean_bed(self) -> None:
        try:
            self._send(
                "nurse", "POST", f"/beds/{self.bed_id}/status", 200, json={"status": "available"}
            )
            self._dirty = False
        except (ProbeFailed, httpx.HTTPError, ValueError):
            pass  # the next cycle cleans up first, and counts it

    def _recover(self) -> None:
        stays = self._send(
            "doctor", "GET", "/admissions", 200,
            params={"patient_id": self.patient_id, "status": "admitted"},
        )  # fmt: skip
        for stay in stays:
            self._send(
                "doctor", "POST", f"/admissions/{stay['id']}/cancel", 200,
                json={"reason": "Invoice lag probe clean-up"},
            )  # fmt: skip
        # Refused if the bed is already available, which is fine.
        self._count_request()
        self.api("nurse", "POST", f"/beds/{self.bed_id}/status", json={"status": "available"})


# --- one load-test step ------------------------------------------------------------------


class LagMeasurement:
    """Both lags for the steps of one run. `begin()` before Locust starts, `finish()` after."""

    def __init__(self, version: str, host: str, drain_timeout: float = DRAIN_TIMEOUT_SECONDS):
        self.databases = stack.databases(version)
        self.drain_timeout = drain_timeout
        self.db = stack.Postgres()
        self.backlog = Backlog(self.databases, self.db)
        self.client = httpx.Client(base_url=host, timeout=REQUEST_TIMEOUT_SECONDS, trust_env=False)
        self.probe = InvoiceProbe(gateway_api(self.client))

    def prepare(self) -> None:
        self.probe.prepare()

    def mark(self) -> None:
        self.backlog.mark()

    def drain(self, since: datetime | None = None) -> Drain:
        since = since or self.db.now()
        return wait_for_drain(self.backlog.poll, since, self.drain_timeout)

    def begin(self, traffic_marker: Path) -> None:
        """`traffic_marker` appears when Locust sends its first request, and
        `<traffic_marker>.stopped` when it has stopped its users (see request_log.py)."""
        self.mark()
        self.probe.reset()
        self._start = self.db.now()
        self._stop = threading.Event()
        stopped = traffic_marker.with_name(traffic_marker.name + ".stopped")
        self._thread = threading.Thread(
            target=self.probe.run,
            args=(traffic_marker.exists, lambda: self._stop.is_set() or stopped.exists()),
            daemon=True,
        )
        self._thread.start()

    def finish(self) -> dict[str, Any]:
        end = self.db.now()
        self._stop.set()
        # Drained first: the probe's wait for its last invoices must not count as drain time.
        drain = self.drain(end)
        # The probe ends by itself: every wait in it has a limit.
        self._thread.join(timeout=INVOICE_TIMEOUT_SECONDS + 10 * REQUEST_TIMEOUT_SECONDS)
        if self._thread.is_alive():
            raise stack.StackError("The invoice probe did not stop")
        output = stack.psql(self.databases.audit, audit_lag_sql(self._start, end))
        samples = [float(line) for line in output.split()]
        return {
            # The step's limits on PostgreSQL's clock, so the query can be repeated.
            "window": {"from": self._start.isoformat(), "to": end.isoformat()},
            "audit_lag": audit_lag_result(samples, drain),
            "invoice_lag": self.probe.result(),
        }

    def close(self) -> None:
        self.client.close()
        self.db.close()


# --- the summary -------------------------------------------------------------------------


def _number(value: float | None) -> str:
    return "—" if value is None else f"{value:.3f}"


def _complete(complete: bool) -> str:
    return "yes" if complete else "**incomplete**"


def summary_lines(steps: list[dict[str, Any]]) -> list[str]:
    measured = [s for s in steps if "audit_lag" in s]
    if not measured:
        return []
    lines = [
        "",
        "## Audit lag (`recorded_at - occurred_at`, every entry of the step, nearest-rank)",
        "",
        "| Staff | Entries | Missing | Percentiles | p50 s | p95 s | max s | Drain s |",
        "|---:|---:|---:|---|---:|---:|---:|---:|",
    ]
    for s in measured:
        a = s["audit_lag"]
        drain = a["drain_seconds"]
        missing = f"{a['missing']} (may be out of date)" if a.get("missing_stale") else a["missing"]
        lines.append(
            f"| {s['users']} | {a['events']} | {missing} | {_complete(a['complete'])} | "
            f"{_number(a.get('p50_s'))} | {_number(a.get('p95_s'))} | {_number(a.get('max_s'))} | "
            f"{'not drained' if drain is None else f'{drain:.1f}'} |"
        )
    first = measured[0]["invoice_lag"]
    lines += [
        "",
        "Drain: from the step's end until every event of the step had its audit entry (and, in "
        "the microservices, Billing had handled every admission event), at "
        f"{DRAIN_INTERVAL_SECONDS} s resolution. The next step starts only after it. Entries "
        "of events after the step's end (requests still running then) are waited for but are "
        "not in the percentiles. In M-sync the entry is written in the request.",
        "",
        "## Invoice lag (discharge response to invoice, timed on the host)",
        "",
        "| Staff | Slots | Discharges | OK | Failed | Timed out | Percentiles "
        "| p50 s | p95 s | max s | Probe req/s |",
        "|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|",
    ]
    for s in measured:
        i = s["invoice_lag"]
        lines.append(
            f"| {s['users']} | {i['slots']} | {i['discharges']} | {i['ok']} | {i['failed']} | "
            f"{i['timed_out']} | {_complete(i['complete'])} | {_number(i.get('p50_s'))} | "
            f"{_number(i.get('p95_s'))} | {_number(i.get('max_s'))} | {i['requests_per_s']} |"
        )
    for s in measured:
        if error := s["invoice_lag"].get("error"):
            lines += [
                "",
                f"**The invoice probe at {s['users']} staff stopped with an error**, so that "
                f"step's invoice lag is incomplete: `{error}`",
            ]
    lines += [
        "",
        f"One probe patient is admitted and discharged on a fixed schedule, one slot every "
        f"{PROBE_INTERVAL_SECONDS:g} s while Locust sends traffic, whether or not earlier "
        "invoices have arrived. A slot passed over because the system was still busy with the "
        "one before has no discharge, and marks the step incomplete, as do failures and "
        f"timeouts (after {first['timeout_s']:.0f} s), which are not in the percentiles. One "
        f"query every {first['poll_interval_s']} s follows all pending invoices, so a value is "
        "high by up to one interval and one request. The probe's requests are load on top of "
        "the simulated staff and are not in Locust's numbers; its events are among the audit "
        "entries. It queries only while an invoice is pending, so a version whose invoices "
        "take longer receives more of them: the column above is each step's measured rate. "
        "Invoices still pending when the traffic ends are waited for, under less load.",
    ]
    return lines
