"""`loadtests/generalise_programs.py`: names go, and nothing else in the file changes."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

import generalise_programs  # noqa: E402

KNOWN = {"example-chat.exe": "chat app"}
RECORD = {
    "run": "a run",
    "calibration_s": [0.1, 0.25],
    "busiest_window": {
        "total_pct": 9.0,
        "programs_pct": {
            "Example-Chat.exe": 4.1,
            "svchost.exe": 2.2,
            "MsMpEng.exe": 1.1,
            "never-heard-of.exe": 1.0,
            "nor-of-this.exe": 0.6,
        },
    },
    "containers": {"db": {"cpu_seconds": 1.50}},
}
GROUPS = {"chat app": 4.1, "Windows services": 3.3, "other": 1.6}


def recorded(newline: str) -> bytes:
    return json.dumps(RECORD, indent=2).replace("\n", newline).encode()


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_names_become_categories_and_every_other_byte_stays(newline):
    after = generalise_programs.generalise(recorded(newline), KNOWN)

    window = RECORD["busiest_window"] | {"programs_pct": GROUPS}
    wanted = json.dumps(RECORD | {"busiest_window": window}, indent=2)
    assert after == wanted.replace("\n", newline).encode()


def test_the_largest_category_comes_first():
    after = json.loads(generalise_programs.generalise(recorded("\n"), KNOWN))

    assert list(after["busiest_window"]["programs_pct"]) == list(GROUPS)


def test_a_second_run_changes_nothing():
    once = generalise_programs.generalise(recorded("\n"), KNOWN)

    assert generalise_programs.generalise(once, {}) == once


def test_a_record_without_names_stays_as_it_is():
    data = b'{"outside_load": {"mean_pct": 33.0}}'

    assert generalise_programs.generalise(data, KNOWN) == data


def test_a_category_outside_the_list_is_refused(tmp_path):
    path = tmp_path / "categories.json"
    path.write_text('{"example.exe": "example"}')

    with pytest.raises(SystemExit, match="not a category"):
        generalise_programs.read_categories(path)
