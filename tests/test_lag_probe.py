"""The audit and invoice lag measurements, without a running stack."""

import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

import lag_probe  # noqa: E402
import stack  # noqa: E402

T0 = datetime(2026, 1, 1, 12, 0, 0)


def test_percentiles():
    samples = [float(n) for n in range(100, 0, -1)]  # unsorted on purpose

    assert lag_probe.percentiles(samples) == {"p50": 50.0, "p95": 95.0, "max": 100.0}


def test_percentiles_are_nearest_rank_so_every_value_was_observed():
    assert lag_probe.percentiles([1.0, 2.0, 3.0, 10.0]) == {"p50": 2.0, "p95": 10.0, "max": 10.0}


def test_percentiles_of_one_sample_are_that_sample():
    assert lag_probe.percentiles([0.25]) == {"p50": 0.25, "p95": 0.25, "max": 0.25}


def test_percentiles_of_nothing_are_nothing():
    assert lag_probe.percentiles([]) == {}


class FakeTime:
    def __init__(self):
        self.now = 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def state(at, unaudited=0, unbilled=0, events=10, audit_max=10):
    return lag_probe.State(
        db_time=T0 + timedelta(seconds=at),
        events=events,
        unaudited=unaudited,
        unbilled=unbilled,
        audit_max=audit_max,
    )


def drain(states, timeout=60.0):
    fake = FakeTime()

    def poll():
        value = states(fake.now)
        if isinstance(value, Exception):
            raise value
        return value

    return lag_probe.wait_for_drain(
        poll, T0, timeout, quiet=3.0, interval=0.5, clock=fake.clock, sleep=fake.sleep
    )


def test_the_drain_waits_for_every_event_and_times_it_on_the_database_clock():
    result = drain(lambda now: state(now, unaudited=5 if now < 7 else 0))

    assert result.complete
    assert result.seconds == 7.0  # when it became clear, not when the quiet time was over
    assert (result.unaudited, result.unbilled) == (0, 0)


def test_new_events_restart_the_quiet_time():
    """A request still running when the step ended may publish after the backlog looked clear."""
    result = drain(lambda now: state(now, events=10 if now < 2 else 11))

    assert result.seconds == 2.0


def test_events_billing_has_not_handled_keep_the_drain_open():
    result = drain(lambda now: state(now, unbilled=1 if now < 4 else 0))

    assert result.seconds == 4.0


def test_a_drain_that_runs_out_of_time_says_what_is_missing():
    result = drain(lambda now: state(now, unaudited=3, unbilled=2), timeout=5.0)

    assert not result.complete
    assert result.seconds is None
    assert (result.unaudited, result.unbilled) == (3, 2)


def test_a_drain_that_could_never_read_the_database_is_not_complete():
    result = drain(lambda now: OSError("no database"), timeout=5.0)

    assert not result.complete
    assert result.unaudited is None
    assert result.errors > 0


class FakeTables:
    """The few queries the backlog makes, over in-memory tables."""

    def __init__(self):
        self.outbox: dict[str, list[tuple[int, str, str, datetime]]] = {}
        self.audited: set[str] = set()
        self.billed: set[str] = set()

    def add(self, database, event_id, routing_key="patients.PatientRegistered", at=T0):
        rows = self.outbox.setdefault(database, [])
        rows.append((len(rows) + 1, event_id, routing_key, at))

    def __call__(self, database, sql, params=()):
        rows = self.outbox.get(database, [])
        if "clock_timestamp" in sql:
            return [(T0,)]
        if "max(id), 0) FROM outbox" in sql:
            return [(len(rows),)]
        if "max(id), 0) FROM audit_log" in sql:
            return [(len(self.audited),)]
        if "FROM audit_log WHERE event_id" in sql:
            return [(e,) for e in params[0] if e in self.audited]
        if "FROM billing_processed_events" in sql:
            return [(e,) for e in params[0] if e in self.billed]
        floor = params[0]
        before = params[1] if len(params) > 1 else None
        return [
            (row_id, event_id, key)
            for row_id, event_id, key, at in rows
            if row_id > floor and (before is None or at < before)
        ]


def test_the_backlog_follows_only_the_events_written_after_the_mark():
    tables = FakeTables()
    tables.add("hms_patients", "old")
    backlog = lag_probe.Backlog(stack.databases("ms"), tables)
    backlog.mark()
    tables.add("hms_patients", "new")
    tables.add("hms_admissions", "admitted", "admissions.PatientAdmitted")

    first = backlog.poll()
    tables.audited |= {"new", "admitted"}
    second = backlog.poll()
    tables.billed.add("admitted")
    third = backlog.poll()

    assert (first.events, first.unaudited, first.unbilled) == (2, 2, 1)
    assert (second.unaudited, second.unbilled) == (0, 1)
    assert (third.unaudited, third.unbilled) == (0, 0)


def test_the_monoliths_bill_in_the_request_so_only_the_audit_can_lag():
    tables = FakeTables()
    backlog = lag_probe.Backlog(stack.databases("m-async"), tables)
    backlog.mark()
    tables.add("hms_mono", "admitted", "admissions.PatientAdmitted")

    assert backlog.poll().unbilled == 0


def test_the_backlog_can_be_limited_to_events_from_before_a_moment():
    tables = FakeTables()
    backlog = lag_probe.Backlog(stack.databases("m-async"), tables)
    backlog.mark()
    tables.add("hms_mono", "during-the-fault", at=T0)
    tables.add("hms_mono", "afterwards", at=T0 + timedelta(seconds=30))

    assert backlog.poll(before=T0 + timedelta(seconds=10)).events == 1


def test_the_audit_lag_query_takes_the_step_from_the_database_clock():
    query = lag_probe.audit_lag_sql(T0, T0 + timedelta(seconds=60.5))

    assert "recorded_at - occurred_at" in query
    assert "BETWEEN '2026-01-01T12:00:00' AND '2026-01-01T12:01:00.500000'" in query


def test_missing_events_mark_the_audit_percentiles_incomplete():
    drained = lag_probe.Drain(None, unaudited=2, unbilled=0, errors=0)

    result = lag_probe.audit_lag_result([0.1, 0.3], drained)

    assert result == {
        "events": 2,
        "missing": 2,
        "missing_billing": 0,
        "complete": False,
        "drain_seconds": None,
        "p50_s": 0.1,
        "p95_s": 0.3,
        "max_s": 0.3,
    }


def test_a_step_without_audit_entries_has_no_percentiles():
    result = lag_probe.audit_lag_result([], lag_probe.Drain(0.0, 0, 0, 0))

    assert result["events"] == 0
    assert not {"p50_s", "p95_s", "max_s"} & set(result)


class VirtualTime:
    """A clock for several threads: it moves on only when every one of them is waiting."""

    def __init__(self):
        self.now = 0.0
        self._changed = threading.Condition()
        self._running = 1  # the test's own thread
        self._waiting = []  # [wake at, woken]

    def clock(self):
        return self.now

    def sleep(self, seconds):
        with self._changed:
            entry = [self.now + max(seconds, 0.0), False]
            self._waiting.append(entry)
            self._running -= 1
            self._advance()
            assert self._changed.wait_for(lambda: entry[1], timeout=10), "the clock stuck"

    def spawn(self, target):
        def body():
            try:
                target()
            finally:
                with self._changed:
                    self._running -= 1
                    self._advance()

        with self._changed:
            self._running += 1
        thread = threading.Thread(target=body, daemon=True)
        thread.start()

        def join():
            with self._changed:
                self._running -= 1
                self._advance()
            thread.join(timeout=10)
            assert not thread.is_alive()
            with self._changed:
                self._running += 1

        return join

    def _advance(self):
        if self._running or not self._waiting:
            return
        self.now = max(self.now, min(at for at, _ in self._waiting))
        for entry in [e for e in self._waiting if e[0] <= self.now]:
            entry[1] = True
            self._waiting.remove(entry)
            self._running += 1
        self._changed.notify_all()


class FakeHospital:
    """Answers the invoice probe's requests, each taking 10 ms. The invoice of the n-th
    discharge (from 0) exists `lag(n)` seconds after the discharge was answered."""

    def __init__(self, time, lag=lambda n: 0.5, refuse=None, hang=None, slow=None):
        self.time, self.lag, self.refuse, self.hang = time, lag, refuse, hang
        self.slow = dict(slow or {})  # path ending: seconds, the first time only
        self.calls, self.limits, self.admissions, self.invoice_at = [], [], 0, {}

    def __call__(self, role, method, path, **kwargs):
        self.calls.append((role, method, path))
        self.time.sleep(0.01)
        for ending in [e for e in self.slow if path.endswith(e)]:
            self.time.sleep(self.slow.pop(ending))
        if self.hang and path.startswith(self.hang):
            self.time.sleep(10)
            raise httpx.ReadTimeout("hung")
        if self.refuse == (method, path.split("/")[1]):
            return httpx.Response(503, json={})
        if method == "POST" and path == "/wards":
            return httpx.Response(201, json={"id": "ward"})
        if method == "POST" and path == "/wards/ward/beds":
            return httpx.Response(201, json={"id": "bed"})
        if method == "POST" and path == "/patients":
            return httpx.Response(201, json={"id": "patient"})
        if method == "POST" and path == "/admissions":
            self.admissions += 1
            return httpx.Response(201, json={"id": f"stay-{self.admissions}"})
        if method == "GET" and path == "/billing/accounts":
            limit = kwargs["params"]["limit"]
            self.limits.append(limit)
            newest_first = [
                {"admission_id": stay, "status": "paid" if self.time.now >= at else "open"}
                for stay, at in reversed(self.invoice_at.items())
            ]
            return httpx.Response(200, json=newest_first[:limit])
        if path.endswith("/discharge"):
            number = len(self.invoice_at)
            self.invoice_at[path.split("/")[2]] = self.time.now + self.lag(number)
        if method == "GET" and path == "/admissions":
            return httpx.Response(200, json=[{"id": "left-over"}])
        return httpx.Response(200, json={})


def probe(hospital, time, **options):
    made = lag_probe.InvoiceProbe(
        hospital, clock=time.clock, sleep=time.sleep, spawn=time.spawn, **options
    )
    made.prepare()
    return made


def run_for(made, time, seconds):
    start = time.now
    made.run(traffic=lambda: True, stop=lambda: time.now >= start + seconds)
    return made.result()


def counts(result):
    return tuple(result[k] for k in ("slots", "discharges", "ok", "timed_out", "failed"))


def test_the_invoice_probe_times_from_the_discharge_response_to_the_invoice():
    time = VirtualTime()
    hospital = FakeHospital(time, lag=lambda n: 0.3)

    result = run_for(probe(hospital, time), time, 2)

    assert counts(result) == (1, 1, 1, 0, 0)
    assert result["complete"]
    assert result["p50_s"] == pytest.approx(0.3, abs=0.12)  # a poll interval and a query
    assert ("nurse", "POST", "/beds/bed/status") in hospital.calls


def test_slow_invoices_do_not_thin_out_the_slowest_samples():
    """The review's case: lag grows by half a second each second, so a discharge every 2 s
    has 30 samples of 0, 1, ... 29 s. Waiting for each invoice before the next discharge
    gave 9 samples, p50 4.7 s and p95 23.9 s."""
    time = VirtualTime()
    hospital = FakeHospital(time, lag=lambda n: float(n))

    result = run_for(probe(hospital, time), time, 60)

    assert counts(result) == (30, 30, 30, 0, 0)
    assert result["missed"] == 0
    assert result["complete"]
    assert result["p50_s"] == pytest.approx(14.0, abs=0.15)
    assert result["p95_s"] == pytest.approx(28.0, abs=0.15)
    assert result["max_s"] == pytest.approx(29.0, abs=0.15)


def test_the_polling_rate_does_not_grow_with_the_number_of_invoices_pending():
    time = VirtualTime()
    hospital = FakeHospital(time, lag=lambda n: 20.0)
    made = probe(hospital, time)

    run_for(made, time, 30)

    queries = len(hospital.limits)
    assert queries / time.now <= 1 / (0.1 + 0.01) + 0.1  # one loop, however many wait
    assert min(hospital.limits) >= 16  # everything that can be pending within the timeout


def test_each_invoice_is_matched_to_its_own_admission():
    time = VirtualTime()
    hospital = FakeHospital(time, lag=lambda n: (7.0, 1.0)[n])
    made = probe(hospital, time)

    run_for(made, time, 4)

    assert made.lags == pytest.approx([1.0, 7.0], abs=0.12)  # the second came first


def test_stopping_waits_for_the_invoices_still_pending():
    time = VirtualTime()

    result = run_for(probe(FakeHospital(time, lag=lambda n: 12.0), time), time, 6)

    assert counts(result) == (3, 3, 3, 0, 0)
    assert result["p50_s"] == pytest.approx(12.0, abs=0.12)


def test_an_invoice_that_never_comes_is_counted_as_timed_out_not_dropped():
    time = VirtualTime()

    result = run_for(probe(FakeHospital(time, lag=lambda n: 1e9), time, timeout=5.0), time, 4)

    assert counts(result) == (2, 2, 0, 2, 0)
    assert not result["complete"]
    assert "p50_s" not in result


@pytest.mark.parametrize("ending", ["/admissions", "/beds/bed/status"])
def test_a_slot_missed_because_the_system_was_slow_marks_the_step_incomplete(ending):
    time = VirtualTime()
    hospital = FakeHospital(time, slow={ending: 5.0})
    made = probe(hospital, time)

    result = run_for(made, time, 12)

    assert result["slots"] == 6
    assert result["missed"] >= 1
    assert result["discharges"] == 6 - result["missed"]
    assert not result["complete"]


def test_a_slow_bed_clean_up_does_not_lengthen_the_pending_invoice():
    time = VirtualTime()
    made = probe(FakeHospital(time, slow={"/beds/bed/status": 5.0}), time)

    run_for(made, time, 2)

    assert made.lags == pytest.approx([0.5], abs=0.12)


@pytest.mark.parametrize("refused", [("POST", "admissions"), ("POST", "beds")])
def test_a_refused_step_is_counted_and_the_next_cycle_cleans_up_first(refused):
    time = VirtualTime()
    hospital = FakeHospital(time, refuse=refused)
    made = probe(hospital, time)

    made.discharge()
    hospital.refuse, before = None, len(hospital.calls)
    made.discharge()

    assert made.result()["failed"] == (1 if refused[1] == "admissions" else 0)
    assert made.result()["cleanup_needed"] == 1
    assert ("doctor", "GET", "/admissions") in hospital.calls[before:]
    assert ("doctor", "POST", "/admissions/left-over/cancel") in hospital.calls[before:]


def test_a_hung_system_fails_the_probe_without_hanging_it():
    time = VirtualTime()

    result = run_for(probe(FakeHospital(time, hang="/billing"), time, timeout=30.0), time, 2)

    assert result["timed_out"] == 1
    assert time.now <= 30 + 10 + 1  # the deadline, plus at most one request's own timeout


def test_the_probe_waits_for_traffic_and_stops_when_it_ends():
    time = VirtualTime()
    made = probe(FakeHospital(time), time, interval=2.0)
    ready = time.now

    made.run(traffic=lambda: ready + 4 <= time.now, stop=lambda: time.now >= ready + 10)

    result = made.result()
    assert result["attempts"] == 3  # at 4, 6 and 8 s
    assert (result["slots"], result["missed"]) == (3, 0)


def test_the_probe_reports_its_own_load():
    time = VirtualTime()
    hospital = FakeHospital(time, lag=lambda n: 0.0)
    made = probe(hospital, time)

    result = run_for(made, time, 2)

    assert result["requests"] == 4  # admit, discharge, one poll, clean the bed
    assert result["requests_per_s"] == pytest.approx(2.0, abs=0.1)


class Broken(FakeHospital):
    """Raises what the probe does not expect, at the n-th request to a path ending so."""

    def __init__(self, time, ending, nth, **options):
        super().__init__(time, **options)
        self.ending, self.left = ending, nth

    def __call__(self, role, method, path, **kwargs):
        if path.endswith(self.ending):
            self.left -= 1
            if self.left <= 0:
                raise RuntimeError("no token from Keycloak")
        return super().__call__(role, method, path, **kwargs)


@pytest.mark.parametrize(
    "ending,nth", [("/admissions", 1), ("/admissions", 2), ("/billing/accounts", 2)]
)
def test_a_thread_that_dies_leaves_the_step_incomplete_with_the_reason(ending, nth):
    time = VirtualTime()
    made = probe(Broken(time, ending, nth), time)

    result = run_for(made, time, 10)

    assert not result["complete"]
    assert result["error"] == "RuntimeError: no token from Keycloak"


def test_a_probe_that_ran_to_the_end_has_no_error_and_a_new_step_forgets_one():
    time = VirtualTime()
    made = probe(Broken(time, "/admissions", 1), time)
    run_for(made, time, 2)

    made.reset()

    assert made.result()["error"] is None


def test_the_summary_says_why_the_probe_stopped():
    time = VirtualTime()
    made = probe(Broken(time, "/admissions", 2), time)
    invoice = run_for(made, time, 6)
    audit = lag_probe.audit_lag_result([0.1], drain(lambda now: state(now)))

    text = "\n".join(
        lag_probe.summary_lines([{"users": 5, "audit_lag": audit, "invoice_lag": invoice}])
    )

    assert "at 5 staff" in text
    assert "RuntimeError: no token from Keycloak" in text


def test_drain_seconds_do_not_include_waiting_for_the_probes_invoices(monkeypatch):
    start = datetime(2026, 1, 1)
    now = [start]
    measurement = object.__new__(lag_probe.LagMeasurement)

    class Probe:
        def join(self, timeout=None):
            now[0] += timedelta(seconds=25)  # invoices still pending

        def is_alive(self):
            return False

        def result(self):
            return {}

    class Database:
        def now(self):
            return now[0]

    measurement.db, measurement.probe = Database(), Probe()
    measurement.databases = stack.databases("ms")
    measurement._start, measurement._stop = start, threading.Event()
    measurement._thread = Probe()
    measurement.drain = lambda since: lag_probe.Drain((now[0] - since).total_seconds(), 0, 0, 0)
    monkeypatch.setattr(lag_probe.stack, "psql", lambda *args: "")

    assert measurement.finish()["audit_lag"]["drain_seconds"] == 0.0


def test_missing_counts_are_marked_when_the_last_polls_failed():
    result = drain(lambda now: state(now, unaudited=3) if now < 2 else OSError(), timeout=5.0)

    assert result.stale
    assert result.unaudited == 3
    assert lag_probe.audit_lag_result([0.1], result)["missing_stale"]
    assert not drain(lambda now: state(now, unaudited=3), timeout=5.0).stale


def test_the_load_tests_patient_search_can_never_find_the_probe_patient():
    """Locust would otherwise put the probe's patient in its own pool and admit them."""
    sent = {}

    def api(role, method, path, **kwargs):
        sent[path] = kwargs.get("json")
        return httpx.Response(201, json={"id": "made"})

    lag_probe.InvoiceProbe(api).prepare()

    terms = [a + b for a in "aeiou" for b in "lnrst"] + ["son", "ez", "ll", "ri"]
    for field in ("given_name", "family_name"):
        name = sent["/patients"][field].lower()
        assert not [term for term in terms if term in name], name
