"""What the load test's inpatient stay does with its bed and patient, healthy or not."""

import sys
from collections import deque
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

from inpatient import inpatient_stay  # noqa: E402


class Response:
    def __init__(self, status_code, body=None):
        self.status_code, self.body = status_code, body
        self.ok = 0 < status_code < 400

    def json(self):
        return self.body


class Client:
    """Answers each (method, path) from a script; the healthy answer otherwise."""

    def __init__(self, **answers):
        self.answers = {name: list(values) for name, values in answers.items()}
        self.calls = []

    def answer(self, name, default):
        queued = self.answers.get(name)
        return queued.pop(0) if queued else default

    def post(self, path, **kwargs):
        self.calls.append(("POST", path, kwargs.get("json"), kwargs.get("name")))
        if path == "/admissions":
            return self.answer("admit", Response(201, {"id": "stay"}))
        if path.endswith("/discharge"):
            return self.answer("discharge", Response(200))
        return self.answer("clean", Response(200))

    def get(self, path, **kwargs):
        self.calls.append(("GET", path, kwargs.get("params"), kwargs.get("name")))
        return self.answer("check", Response(200, []))


class Ward:
    def __init__(self):
        self.beds, self.patients = deque(["bed-1", "bed-2"]), deque(["pat-1", "pat-2"])
        self.held, self.doubtful = deque(), set()

    def stay(self, client):
        inpatient_stay(client, lambda role: {}, self.beds, self.patients, self.held, self.doubtful)

    def state(self):
        return list(self.beds), list(self.patients), list(self.held)


def test_a_healthy_stay_sends_the_same_three_requests_and_returns_both():
    ward, client = Ward(), Client()

    ward.stay(client)

    assert client.calls == [
        (
            "POST",
            "/admissions",
            {"patient_id": "pat-1", "bed_id": "bed-1", "reason": "Load test stay"},
            "POST /admissions",
        ),
        (
            "POST",
            "/admissions/stay/discharge",
            {"disposition": "home"},
            "POST /admissions/{id}/discharge",
        ),
        ("POST", "/beds/bed-1/status", {"status": "available"}, "POST /beds/{id}/status"),
    ]
    assert ward.state() == (["bed-2", "bed-1"], ["pat-2", "pat-1"], [])


@pytest.mark.parametrize("status", [502, 503])
def test_a_refused_admission_gives_the_bed_back(status):
    ward, client = Ward(), Client(admit=[Response(status)])

    ward.stay(client)

    assert ward.state() == (["bed-2", "bed-1"], ["pat-2", "pat-1"], [])
    assert len(client.calls) == 1
    # A 502 may follow an admission the service did carry out; a 503 is its own refusal.
    assert ward.doubtful == ({"pat-1"} if status == 502 else set())


@pytest.mark.parametrize("status", [409, 422])
def test_any_other_refusal_still_retires_the_bed(status):
    ward, client = Ward(), Client(admit=[Response(status)])

    ward.stay(client)

    assert ward.state() == (["bed-2"], ["pat-2", "pat-1"], [])


@pytest.mark.parametrize("status", [0, 504])
def test_a_lost_answer_that_saved_nothing_gives_the_bed_back(status):
    ward, client = Ward(), Client(admit=[Response(status)])

    ward.stay(client)

    assert ward.state() == (["bed-2", "bed-1"], ["pat-2", "pat-1"], [])
    assert client.calls[1][:3] == (
        "GET",
        "/admissions",
        {"patient_id": "pat-1", "status": "admitted"},
    )
    assert ward.doubtful == {"pat-1"}  # it may still be committed, after the check


def test_a_lost_answer_for_a_saved_admission_carries_the_stay_on():
    ward = Ward()
    client = Client(admit=[Response(0)], check=[Response(200, [{"id": "saved"}])])

    ward.stay(client)

    assert [call[1] for call in client.calls[2:]] == [
        "/admissions/saved/discharge",
        "/beds/bed-1/status",
    ]
    assert ward.state() == (["bed-2", "bed-1"], ["pat-2", "pat-1"], [])


def test_an_admission_that_cannot_be_checked_still_gives_the_bed_back():
    ward, client = Ward(), Client(admit=[Response(0)], check=[Response(0)])

    ward.stay(client)

    assert ward.state() == (["bed-2", "bed-1"], ["pat-2", "pat-1"], [])
    assert ward.doubtful == {"pat-1"}


def doubt_the_first_patient():
    ward = Ward()
    ward.stay(Client(admit=[Response(0)], check=[Response(0)]))
    ward.patients.reverse()  # pat-1 is next
    return ward


def test_a_doubtful_patient_is_checked_before_being_admitted_again():
    ward, client = doubt_the_first_patient(), Client()

    ward.stay(client)

    assert [call[:2] for call in client.calls[:2]] == [
        ("GET", "/admissions"),
        ("POST", "/admissions"),
    ]
    assert ward.doubtful == set()


def found(stay_bed):
    return Response(200, [{"id": "saved", "current_bed_id": stay_bed}])


def test_a_doubtful_patient_who_was_admitted_is_discharged_not_admitted_again():
    ward = doubt_the_first_patient()  # pools: beds 2, 1; patients 1, 2
    client = Client(check=[found("bed-9")])

    ward.stay(client)

    assert [call[1] for call in client.calls] == [
        "/admissions",
        "/admissions/saved/discharge",
        "/beds/bed-9/status",
    ]
    assert ward.doubtful == set()
    # The bed taken for this task was never used, and the stay's bed is free again.
    assert ward.state() == (["bed-1", "bed-2", "bed-9"], ["pat-2", "pat-1"], [])


def test_the_bed_of_a_found_stay_is_not_put_into_the_pool_twice():
    ward = doubt_the_first_patient()

    ward.stay(Client(check=[found("bed-1")]))

    assert ward.state() == (["bed-1", "bed-2"], ["pat-2", "pat-1"], [])


def test_a_found_stay_that_cannot_be_discharged_holds_its_own_bed():
    ward = doubt_the_first_patient()

    ward.stay(Client(check=[found("bed-9")], discharge=[Response(503)]))

    assert ward.state() == (["bed-1", "bed-2"], ["pat-2"], [("bed-9", "saved", "pat-1")])

    ward.stay(Client(check=[found("bed-9")]))  # finished by a later task

    beds, patients, held = ward.state()
    assert sorted(beds) == ["bed-1", "bed-2", "bed-9"]
    assert sorted(patients) == ["pat-1", "pat-2"]
    assert held == []


def test_a_doubtful_patient_who_still_cannot_be_checked_is_not_admitted():
    ward, client = doubt_the_first_patient(), Client(check=[Response(503)])

    ward.stay(client)

    assert [call[0] for call in client.calls] == ["GET"]
    assert ward.doubtful == {"pat-1"}
    assert sorted(ward.beds) == ["bed-1", "bed-2"]


@pytest.mark.parametrize("status", [0, 500, 502, 503])
def test_a_failed_discharge_keeps_the_admitted_patient_out_of_the_pool(status):
    ward, client = Ward(), Client(discharge=[Response(status)])

    ward.stay(client)

    assert ward.state() == (["bed-2"], ["pat-2"], [("bed-1", "stay", "pat-1")])


def test_a_held_stay_is_finished_before_the_next_one():
    ward = Ward()
    ward.stay(Client(discharge=[Response(503)]))
    client = Client(check=[Response(200, [{"id": "stay", "current_bed_id": "bed-1"}])])

    ward.stay(client)

    assert [call[1] for call in client.calls] == [
        "/admissions",  # the check
        "/admissions/stay/discharge",
        "/beds/bed-1/status",
        "/admissions",  # and then the stay this task is for
        "/admissions/stay/discharge",
        "/beds/bed-2/status",
    ]
    assert ward.state() == (["bed-1", "bed-2"], ["pat-1", "pat-2"], [])


def test_a_held_stay_whose_discharge_was_saved_after_all_only_needs_the_bed_cleaned():
    ward = Ward()
    ward.stay(Client(discharge=[Response(0)]))
    client = Client()  # the check finds no admitted stay

    ward.stay(client)

    assert [call[1] for call in client.calls[:2]] == ["/admissions", "/beds/bed-1/status"]
    assert not ward.held


def test_a_held_stay_that_still_cannot_be_discharged_stays_held():
    ward = Ward()
    ward.stay(Client(discharge=[Response(503)]))

    ward.stay(Client(check=[Response(0)]))

    assert list(ward.held) == [("bed-1", "stay", "pat-1")]
    assert "pat-1" not in ward.patients


def test_with_every_bed_busy_nothing_is_sent():
    ward, client = Ward(), Client()
    ward.beds.clear()

    ward.stay(client)

    assert client.calls == []
    assert list(ward.patients) == ["pat-1", "pat-2"]
