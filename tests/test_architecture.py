"""Fitness functions for the boundaries (ADR-0001).

Modules may only use each other's `public` and `events`. A service entry point may only use
its own module.
"""

import ast
from pathlib import Path

import hms.modules

MODULES_DIR = Path(hms.modules.__file__).parent
SERVICES_DIR = MODULES_DIR.parent / "services"
SERVICES = ("admissions", "audit", "billing", "patients", "scheduling")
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


def find_service_violations(services_dir: Path = SERVICES_DIR) -> list[str]:
    """What the entry points import from `hms` beyond their own module and the shared code.

    `app.py`, the shared factory, has no module of its own.
    """
    violations = []
    for path in sorted(services_dir.glob("*.py")):
        name = path.stem
        allowed = ["hms.shared", "hms.config"]
        if name not in ("__init__", "app"):
            allowed += [f"hms.modules.{name}", "hms.services.app"]
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                # Name by name, so `from hms import main` is seen as hms.main. A relative
                # import keeps its dots and is refused.
                base = "." * node.level + (node.module or "")
                imported = [f"{base}.{alias.name}" for alias in node.names]
            else:
                continue
            violations += [
                f"{path.name}:{node.lineno} imports {target}"
                for target in imported
                if target.startswith((".", "hms"))
                and not any(target == a or target.startswith(f"{a}.") for a in allowed)
            ]
    return violations


def test_services_import_only_their_module_and_shared():
    assert {path.stem for path in SERVICES_DIR.glob("*.py")} == {"__init__", "app", *SERVICES}
    assert find_service_violations() == []


def test_service_checker_catches_a_violation(tmp_path):
    (tmp_path / "billing.py").write_text(
        "from hms.modules.billing.api import router\n"
        "from hms.services.app import create_service_app\n"
        "from hms.modules.admissions import events\n"
        "from hms import main\n"
    )
    (tmp_path / "app.py").write_text("import hms.modules.audit.service\n")

    assert find_service_violations(tmp_path) == [
        "app.py:1 imports hms.modules.audit.service",
        "billing.py:3 imports hms.modules.admissions.events",
        "billing.py:4 imports hms.main",
    ]
