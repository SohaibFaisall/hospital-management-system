"""`loadtests/run_record.py`: what counts as a loss after a measured run."""

import sys
from pathlib import Path

import pytest

pytest.importorskip("psutil")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

import run_record  # noqa: E402

CHAIN = {"valid": True, "entries_checked": 100, "first_invalid_entry_id": None}
FOUND = {
    "published": 100, "audit_rows": 100, "lost": {}, "unexpected_audit_entries": 0,
    "discharged": 10, "invoices_missing": [], "invoices_repeated": [], "chain": CHAIN,
    "dead_letters": {"audit.all.dead": 0},
}  # fmt: skip


@pytest.mark.parametrize("version", ["m-sync", "m-async", "ms"])
def test_a_complete_system_has_no_problems(version):
    assert run_record.wrong(version, FOUND, (0, 0)) == []


@pytest.mark.parametrize("version", ["m-async", "ms"])
@pytest.mark.parametrize(
    "change",
    [
        {"lost": {"hms_mono": ["e1"]}},
        {"lost": None},
        {"invoices_missing": ["a1"]},
        {"chain": None},
        {"dead_letters": {"audit.all.dead": 1}},
    ],
)
def test_anything_lost_or_unchecked_is_a_problem(version, change):
    assert run_record.wrong(version, FOUND | change, (0, 0))


def test_m_sync_is_judged_by_its_chain_and_its_invoices():
    broken = FOUND | {"chain": CHAIN | {"valid": False}}
    assert run_record.wrong("m-sync", broken, (0, 0))
    assert run_record.wrong("m-sync", FOUND | {"chain": None}, (0, 0))
    assert run_record.wrong("m-sync", FOUND, (0, 3))
    # It has no outbox: what is read from one means nothing here.
    assert run_record.wrong("m-sync", FOUND | {"invoices_missing": ["a1"]}, (0, 0)) == []
