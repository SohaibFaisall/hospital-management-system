"""Replace the program names in recorded runs with categories.

    python loadtests/generalise_programs.py --categories <file> loadtests/results/*/environment.json

`environment.json` may name the programs of the busiest minute (`programs_pct`). Those names say
what somebody had installed or open, so they do not belong in the repository. Parts of Windows
are known here. Every other name comes from the `--categories` file, which stays out of the
repository: `{"<program>": "<category>"}`. A name found in neither becomes "other".

Equal categories are added up. Nothing else in the file changes, and a second run changes
nothing.
"""

import argparse
import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path

WINDOWS = "Windows services"
OTHER = "other"
CATEGORIES = (WINDOWS, "browser", "chat app", "AI assistant", OTHER)
WINDOWS_PROGRAMS = {
    "backgroundtaskhost.exe",
    "dwm.exe",
    "lsass.exe",
    "microsoftstartfeedprovider.exe",
    "msmpeng.exe",
    "softlandingtask.exe",
    "svchost.exe",
    "wudfhost.exe",
}
PROGRAMS = re.compile(rb'(?P<indent>[ \t]*)"programs_pct": (?P<programs>\{[^{}]*\})')


def category(name: str, known: Mapping[str, str]) -> str:
    if name in CATEGORIES:
        return name
    if name.lower() in WINDOWS_PROGRAMS:
        return WINDOWS
    return known.get(name.lower(), OTHER)


def grouped(programs: Mapping[str, float], known: Mapping[str, str]) -> dict[str, float]:
    """The share of each category, largest first."""
    total: dict[str, float] = {}
    for name, share in programs.items():
        group = category(name, known)
        total[group] = total.get(group, 0.0) + share
    return {g: round(s, 1) for g, s in sorted(total.items(), key=lambda item: -item[1])}


def generalise(data: bytes, known: Mapping[str, str]) -> bytes:
    """`data` with the names replaced; every byte outside `programs_pct` stays as it is."""

    def replace(match: re.Match[bytes]) -> bytes:
        groups = grouped(json.loads(match["programs"]), known)
        text = json.dumps(groups, indent=2).encode()
        newline = b"\r\n" if b"\r\n" in match["programs"] else b"\n"
        text = text.replace(b"\n", newline + match["indent"])
        return match["indent"] + b'"programs_pct": ' + text

    return PROGRAMS.sub(replace, data)


def read_categories(path: Path) -> dict[str, str]:
    known = {k.lower(): v for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
    if unknown := set(known.values()) - set(CATEGORIES):
        raise SystemExit(f"not a category: {', '.join(sorted(unknown))}")
    return known


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--categories", type=Path, help="program -> category, kept out of git")
    args = parser.parse_args()
    known = read_categories(args.categories) if args.categories else {}
    for path in args.files:
        before = path.read_bytes()
        after = generalise(before, known)
        if after != before:
            path.write_bytes(after)
            print(f"changed {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
