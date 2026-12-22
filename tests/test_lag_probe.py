"""The audit and invoice lag measurements, without a running stack."""

import sys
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


class FakeHospital:
    """Answers the invoice probe's requests; an invoice appears `polls` polls after discharge."""

    def __init__(self, time, polls=2, refuse=None, hang=None):
        self.time, self.polls, self.refuse, self.hang = time, polls, refuse, hang
        self.calls, self.admissions, self.left = [], 0, 0

    def __call__(self, role, method, path, **kwargs):
        self.calls.append((role, method, path))
        self.time.now += 0.01
        if self.hang and path.startswith(self.hang):
            self.time.now += 10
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
            self.left -= 1
            stay = self.admissions if self.left <= 0 else self.admissions - 1
            return httpx.Response(200, json=[{"admission_id": f"stay-{stay}", "status": "paid"}])
        if path.endswith("/discharge"):
            self.left = self.polls
        if method == "GET" and path == "/admissions":
            return httpx.Response(200, json=[{"id": "left-over"}])
        return httpx.Response(200, json={})


def probe(hospital, time, **options):
    made = lag_probe.InvoiceProbe(hospital, clock=time.clock, sleep=time.sleep, **options)
    made.prepare()
    return made


def test_the_invoice_probe_times_from_the_discharge_response_to_the_invoice():
    time = FakeTime()
    hospital = FakeHospital(time, polls=3)
    made = probe(hospital, time, poll=0.1)

    made.cycle()

    result = made.result()
    assert (result["attempts"], result["ok"], result["failed"], result["timed_out"]) == (1, 1, 0, 0)
    assert result["complete"]
    assert result["p50_s"] == pytest.approx(0.23)  # three polls of 10 ms, two waits of 100 ms
    assert hospital.calls[-1] == ("nurse", "POST", "/beds/bed/status")


def test_an_invoice_that_never_comes_is_counted_as_timed_out_not_dropped():
    time = FakeTime()
    made = probe(FakeHospital(time, polls=10_000), time, timeout=5.0)

    made.cycle()

    result = made.result()
    assert (result["attempts"], result["ok"], result["timed_out"]) == (1, 0, 1)
    assert not result["complete"]
    assert "p50_s" not in result


@pytest.mark.parametrize("refused", [("POST", "admissions"), ("POST", "beds")])
def test_a_refused_step_is_counted_and_the_next_cycle_cleans_up_first(refused):
    time = FakeTime()
    hospital = FakeHospital(time, refuse=refused)
    made = probe(hospital, time)

    made.cycle()
    hospital.refuse, before = None, len(hospital.calls)
    made.cycle()

    assert made.result()["failed"] == (1 if refused[1] == "admissions" else 0)
    assert made.result()["cleanup_needed"] == 1
    assert ("doctor", "GET", "/admissions") in hospital.calls[before:]
    assert ("doctor", "POST", "/admissions/left-over/cancel") in hospital.calls[before:]


def test_a_hung_system_fails_the_probe_without_hanging_it():
    time = FakeTime()
    made = probe(FakeHospital(time, hang="/billing"), time, timeout=30.0)

    made.cycle()

    assert made.result()["timed_out"] == 1
    assert time.now <= 30 + 10 + 1  # the deadline, plus at most one request's own timeout


def test_the_probe_waits_for_traffic_and_stops_when_it_ends():
    time = FakeTime()
    made = probe(FakeHospital(time), time, interval=2.0)

    made.run(traffic=lambda: 4 <= time.now < 10, stop=lambda: time.now >= 10)

    assert made.result()["attempts"] == 3  # at 4, 6 and 8 s


def test_the_probe_reports_its_own_load():
    time = FakeTime()
    made = probe(FakeHospital(time, polls=1), time)

    made.cycle()

    assert made.result()["requests"] == 4  # admit, discharge, one poll, clean the bed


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
