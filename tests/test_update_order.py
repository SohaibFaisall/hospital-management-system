"""`loadtests/update_order.py`: the scenarios, and what counts as a problem."""

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

from update_order import (  # noqa: E402
    OWNERS,
    SCENARIOS,
    Bill,
    Observation,
    Request,
    bill_for,
    outcome,
    override,
)

COMPOSE = yaml.safe_load(
    (Path(__file__).resolve().parents[1] / "compose.yaml").read_text(encoding="utf-8")
)
CLEAN = Observation(
    requests=[Request("admit", 201, 201)],
    dead_letters={"audit.all.dead": 0, "billing.admissions.dead": 0},
    unaudited=0,
    bills=[Bill("normal stay", 65_000, 65_000)],
    ignored=[],
)


@pytest.mark.parametrize("name", SCENARIOS)
def test_every_step_names_a_process_of_its_version(name):
    scenario = SCENARIOS[name]
    for step in scenario.steps:
        assert scenario.version in COMPOSE["services"][step.process]["profiles"], step


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("2-ms-workers-first", "2-ms-admissions-first"),
        ("2-ms-workers-first", "2-ms-tariff-last"),
        ("2-m-async-worker-first", "2-m-async-monolith-first"),
        ("3-ms-admissions-first", "3-ms-scheduling-first"),
    ],
)
def test_the_two_orders_of_a_pair_update_the_same_processes(one, other):
    def updates(name):
        return [step for step in SCENARIOS[name].steps if step.action != "stop"]

    assert sorted(updates(one)) == sorted(updates(other))
    assert updates(one) != updates(other)


def test_a_clean_step_has_no_problems():
    assert outcome(CLEAN) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (
            {"requests": [Request("book", 503, 201)]},
            "book answered 503 instead of 201",
        ),
        (
            {"dead_letters": {"audit.all.dead": 2, "billing.admissions.dead": 0}},
            "2 dead letters in audit.all.dead",
        ),
        ({"unaudited": 3}, "3 events without an audit entry"),
        (
            {"bills": [Bill("emergency stay", 80_000, 65_000)]},
            "emergency stay billed 65000 instead of 80000",
        ),
        ({"bills": [Bill("normal stay", 65_000, None)]}, "normal stay has no invoice"),
        ({"ignored": ["emergency flag"]}, "the updated process ignores the emergency flag"),
    ],
)
def test_each_kind_of_damage_is_a_problem(change, problem):
    assert outcome(Observation(**(vars(CLEAN) | change))) == [problem]


@pytest.mark.parametrize(
    ("admitted", "total"),
    [({"emergency": True}, 80_000), ({"emergency": False}, 65_000), ({}, 65_000)],
)
def test_a_stay_owes_the_second_fee_once_admissions_accepts_the_flag(admitted, total):
    """An `admissions` that is not updated ignores the flag, so nothing more is owed."""
    assert bill_for(admitted) == total


@pytest.mark.parametrize("name", [n for n, s in SCENARIOS.items() if s.feature < 3])
def test_every_scenario_updates_the_process_that_must_know_the_new_field(name):
    """Without that update, a field that is ignored for ever would look like a clean run."""
    scenario = SCENARIOS[name]
    assert OWNERS[scenario.feature] & {s.process for s in scenario.steps if s.action == "update"}


def test_the_override_changes_only_the_image_of_the_updated_processes():
    assert yaml.safe_load(override({"admissions": "hms:effort-2"})) == {
        "services": {"admissions": {"image": "hms:effort-2"}}
    }
