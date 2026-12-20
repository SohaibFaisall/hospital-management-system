"""Fitness function: modules may only use each other's `public` and `events` (ADR-0001)."""

import ast
from pathlib import Path

import hms.modules

MODULES_DIR = Path(hms.modules.__file__).parent
ALLOWED_CROSS_MODULE = {"public", "events"}


def _imported_modules(tree: ast.AST) -> list[tuple[str, int]]:
    """Every absolute module path imported in a file, with its line number.

    `from hms.modules.patients import public` yields `hms.modules.patients.public`.
    """
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(alias.name, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module.count(".") == 2:  # hms.modules.<name>: names are submodules
                found += [(f"{node.module}.{alias.name}", node.lineno) for alias in node.names]
            else:
                found.append((node.module, node.lineno))
    return found


def find_boundary_violations(modules_dir: Path = MODULES_DIR) -> list[str]:
    violations = []
    for path in sorted(modules_dir.rglob("*.py")):
        relative = path.relative_to(modules_dir)
        if len(relative.parts) < 2:
            continue  # hms/modules/__init__.py
        owner = relative.parts[0]
        for imported, line in _imported_modules(ast.parse(path.read_text(encoding="utf-8"))):
            parts = imported.split(".")
            if parts[:2] != ["hms", "modules"] or len(parts) < 3 or parts[2] == owner:
                continue
            submodule = parts[3] if len(parts) > 3 else None
            if submodule not in ALLOWED_CROSS_MODULE:
                violations.append(f"{relative.as_posix()}:{line} imports {imported}")
    return violations


def test_modules_only_use_each_others_public_api():
    assert find_boundary_violations() == []


def test_checker_catches_a_violation(tmp_path):
    module = tmp_path / "scheduling"
    module.mkdir()
    (module / "service.py").write_text(
        "from hms.modules.patients.models import Patient\nfrom hms.modules.patients import public\n"
    )

    assert find_boundary_violations(tmp_path) == [
        "scheduling/service.py:1 imports hms.modules.patients.models"
    ]
