"""Count what a feature took in each version, from the commits on its branch.

    python loadtests/change_effort.py effort/1-emergency-contact effort/2-emergency-fee

A feature branch has three commits on the base: what both versions need, what only the monolith
needs and what only the microservices need. The effort of a version is the shared part plus its
own. The rules are in docs/superpowers/specs/2026-12-23-phase-3-change-effort-design.md.
"""

import argparse
import subprocess
from dataclasses import dataclass

BASE = "27a8c73"
PARTS = ("shared", "monolith", "microservices")
CATEGORIES = ("production", "migrations and configuration", "tests")
PREFIXES = {
    "src/": "production",
    "tests/": "tests",
    "migrations/": "migrations and configuration",
    "migrations_services/": "migrations and configuration",
    "docker/": "migrations and configuration",
    "compose.yaml": "migrations and configuration",
}


@dataclass(frozen=True)
class Count:
    files: int = 0
    added: int = 0
    removed: int = 0

    def __add__(self, other: "Count") -> "Count":
        return Count(
            self.files + other.files, self.added + other.added, self.removed + other.removed
        )

    def __str__(self) -> str:
        return f"{self.files} files, +{self.added} −{self.removed}" if self.files else "none"


def category(path: str) -> str:
    for prefix, name in PREFIXES.items():
        if path.startswith(prefix):
            return name
    raise ValueError(f"{path} is in no category: a feature branch should not change it")


def count(numstat: str) -> dict[str, Count]:
    """Add up the lines of `git show --numstat`, by category."""
    totals: dict[str, Count] = {}
    for line in numstat.splitlines():
        if line:
            added, removed, path = line.split("\t")
            name = category(path)
            totals[name] = totals.get(name, Count()) + Count(1, int(added), int(removed))
    return totals


def parts(subjects: list[str]) -> None:
    """Refuse a branch whose commits are not exactly the three parts, in order."""
    if [s.partition("]")[0].lstrip("[") for s in subjects] != list(PARTS):
        raise ValueError(f"Expected one commit each for {', '.join(PARTS)}; found {subjects}")


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout


def table(branch: str) -> str:
    log = git("log", "--reverse", "--format=%h %s", f"{BASE}..{branch}").splitlines()
    commits = [line.split(" ", 1) for line in log]
    parts([subject for _, subject in commits])
    # --no-renames: every path is then a plain one.
    counts = [count(git("show", "--numstat", "--no-renames", "--format=", c)) for c, _ in commits]
    rows = [
        f"### `{branch}` ({', '.join(c for c, _ in commits)})",
        "",
        "| | Shared | Monolith only | Microservices only |",
        "|---|---|---|---|",
    ]
    for name in CATEGORIES:
        rows.append(
            f"| {name.capitalize()} | "
            + " | ".join(str(c.get(name, Count())) for c in counts)
            + " |"
        )
    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("branches", nargs="+")
    print("\n\n".join(table(branch) for branch in parser.parse_args().branches))


if __name__ == "__main__":
    main()
