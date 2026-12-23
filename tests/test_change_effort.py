"""The script that counts what a feature took in each version."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

from change_effort import Count, category, count, parts, total  # noqa: E402


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/hms/modules/billing/service.py", "production"),
        ("src/hms/config.py", "migrations and configuration"),
        ("migrations/versions/x.py", "migrations and configuration"),
        ("migrations_services/billing/versions/0002_x.py", "migrations and configuration"),
        ("compose.yaml", "migrations and configuration"),
        ("docker/gateway/ms.conf", "migrations and configuration"),
        ("tests/test_billing.py", "tests"),
    ],
)
def test_each_path_has_one_category(path, expected):
    assert category(path) == expected


def test_an_unexpected_file_is_refused_not_ignored():
    with pytest.raises(ValueError, match="docs/x.md"):
        category("docs/x.md")


def test_lines_and_files_are_added_up_per_category():
    numstat = "3\t1\tsrc/hms/a.py\n2\t0\tsrc/hms/b.py\n5\t0\ttests/test_a.py\n"
    assert count(numstat) == {"production": Count(2, 5, 1), "tests": Count(1, 5, 0)}


def test_a_version_counts_a_file_once_that_both_its_parts_change():
    shared, own = "3\t1\ttests/test_a.py\n1\t0\ttests/test_b.py\n", "2\t0\ttests/test_a.py\n"

    assert total(shared, own) == {"tests": Count(2, 6, 1)}


def test_a_branch_with_the_three_parts_in_order_is_accepted():
    parts(["[shared] a", "[monolith] b", "[microservices] c"])


@pytest.mark.parametrize(
    "subjects",
    [
        ["[shared] a", "[microservices] b"],
        ["[monolith] a", "[shared] b", "[microservices] c"],
        ["[shared] a", "[monolith] b", "[microservices] c", "Fix d"],
    ],
)
def test_a_branch_without_exactly_the_three_parts_is_refused(subjects):
    with pytest.raises(ValueError, match="shared, monolith, microservices"):
        parts(subjects)
