"""Fitness functions for the boundaries (ADR-0001).

Modules may only use each other's `events`; what one module asks another goes through the
`Directory` port, and only the monolith's composition root answers it with a module's
`public`. `hms.shared` depends on no module or application. A service entry point may only
use its own module.
"""

import ast
from pathlib import Path

import hms.modules

MODULES_DIR = Path(hms.modules.__file__).parent
PACKAGE_DIR = MODULES_DIR.parent
SERVICES_DIR = PACKAGE_DIR / "services"
SERVICES = ("admissions", "audit", "billing", "patients", "scheduling")
ALLOWED_CROSS_MODULE = {"events"}
COMPOSITION_ROOT = "main.py"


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
        for imported, line in _absolute_imports(path, modules_dir, "hms.modules"):
            parts = imported.split(".")
            if parts[:2] != ["hms", "modules"] or len(parts) < 3 or parts[2] == owner:
                continue
            submodule = parts[3] if len(parts) > 3 else None
            if submodule not in ALLOWED_CROSS_MODULE:
                violations.append(f"{relative.as_posix()}:{line} imports {imported}")
    return violations


def test_modules_only_use_each_others_events():
    assert find_boundary_violations() == []


def test_checker_catches_a_violation(tmp_path):
    module = tmp_path / "scheduling"
    module.mkdir()
    (module / "service.py").write_text(
        "from hms.modules.patients.models import Patient\nfrom hms.modules.patients import public\n"
    )

    assert find_boundary_violations(tmp_path) == [
        "scheduling/service.py:1 imports hms.modules.patients.models",
        "scheduling/service.py:2 imports hms.modules.patients.public",
    ]


def test_checker_catches_a_relative_import_of_another_module(tmp_path):
    module = tmp_path / "scheduling"
    module.mkdir()
    (module / "service.py").write_text(
        "from ..patients import models\n"
        "from ..patients.events import PatientRegistered\n"
        "from .models import Appointment\n"
        "from .. import billing\n"
    )

    assert find_boundary_violations(tmp_path) == [
        "scheduling/service.py:1 imports hms.modules.patients.models",
        "scheduling/service.py:4 imports hms.modules.billing",
    ]


def _absolute_imports(
    path: Path, package_dir: Path, package_name: str = "hms"
) -> list[tuple[str, int]]:
    """Like `_imported_modules`, for a file of the package `package_name` found in
    `package_dir`, with relative imports resolved."""
    package = [*package_name.split("."), *path.relative_to(package_dir).parts[:-1]]
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            base = package[: len(package) - node.level + 1]
            node.module = ".".join([*base, node.module] if node.module else base)
            node.level = 0
    found = _imported_modules(tree)
    # `from hms import main` names the module `hms.main`, and likewise for a module.
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in ("hms", "hms.modules"):
            found += [(f"{node.module}.{alias.name}", node.lineno) for alias in node.names]
    return found


def find_public_violations(package_dir: Path = PACKAGE_DIR) -> list[str]:
    """A module's `public`, or the whole module (which gives access to it), imported from
    outside both that module and the composition root."""
    violations = []
    for path in sorted(package_dir.rglob("*.py")):
        relative = path.relative_to(package_dir).as_posix()
        if relative == COMPOSITION_ROOT:
            continue
        for imported, line in _absolute_imports(path, package_dir):
            parts = imported.split(".")
            if (
                parts[:2] == ["hms", "modules"]
                and len(parts) > 2
                and parts[3:4] in ([], ["public"])
                and not relative.startswith(f"modules/{parts[2]}/")
            ):
                violations.append(f"{relative}:{line} imports {imported}")
    return violations


def test_only_the_composition_root_imports_a_modules_public():
    assert find_public_violations() == []


def test_public_checker_catches_a_violation(tmp_path):
    for name, source in {
        "main.py": "from hms.modules.patients import public\n",
        "modules/patients/api.py": "from hms.modules.patients import public\n",
        "modules/scheduling/service.py": "from ..patients import public\n",
        "tools/importer.py": "from hms.modules.scheduling.public import practitioner_exists\n",
        "tools/whole.py": "from hms.modules import patients\nfrom ..modules import scheduling\n",
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(source)

    assert find_public_violations(tmp_path) == [
        "modules/scheduling/service.py:1 imports hms.modules.patients.public",
        "tools/importer.py:1 imports hms.modules.scheduling.public",
        "tools/whole.py:1 imports hms.modules.patients",
        "tools/whole.py:2 imports hms.modules.scheduling",
    ]


def find_shared_violations(package_dir: Path = PACKAGE_DIR) -> list[str]:
    """Imports from `hms.shared` of the code that is built on it."""
    above = ("hms.modules", "hms.main", "hms.services")
    violations = []
    for path in sorted((package_dir / "shared").rglob("*.py")):
        relative = path.relative_to(package_dir).as_posix()
        found = {
            (imported, line)
            for imported, line in _absolute_imports(path, package_dir)
            if any(imported == a or imported.startswith(f"{a}.") for a in above)
        }
        violations += [f"{relative}:{line} imports {imported}" for imported, line in sorted(found)]
    return violations


def test_shared_code_depends_on_no_module_or_application():
    assert find_shared_violations() == []


def test_shared_checker_catches_a_violation(tmp_path):
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "wiring.py").write_text(
        "from hms import main\n"
        "from hms.modules.audit import service\n"
        "from ..services.app import create_service_app\n"
        "from hms.shared import db\n"
    )

    assert find_shared_violations(tmp_path) == [
        "shared/wiring.py:1 imports hms.main",
        "shared/wiring.py:2 imports hms.modules.audit.service",
        "shared/wiring.py:3 imports hms.services.app.create_service_app",
    ]


def find_service_violations(services_dir: Path = SERVICES_DIR) -> list[str]:
    """What the files of `hms.services` import from `hms` beyond what each may use.

    An entry point may use its own module, the factory and the shared code. The factory,
    `app.py`, may also use the HTTP directory. Every other file has the shared code only.
    """
    violations = []
    for path in sorted(services_dir.rglob("*.py")):
        relative = path.relative_to(services_dir)
        name = relative.parts[0].removesuffix(".py")
        allowed = ["hms.shared", "hms.config"]
        if name in SERVICES:
            allowed += [f"hms.modules.{name}", "hms.services.app"]
        elif relative.as_posix() == "app.py":
            allowed += ["hms.services.http_directory"]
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
                f"{relative.as_posix()}:{node.lineno} imports {target}"
                for target in imported
                if target.startswith((".", "hms"))
                and not any(target == a or target.startswith(f"{a}.") for a in allowed)
            ]
    return violations


def test_services_import_only_their_module_and_shared():
    files = {p.relative_to(SERVICES_DIR).as_posix() for p in SERVICES_DIR.rglob("*.py")}
    assert files == {f"{name}.py" for name in ("__init__", "app", "http_directory", *SERVICES)}
    assert find_service_violations() == []


def test_service_checker_catches_a_violation(tmp_path):
    (tmp_path / "billing.py").write_text(
        "from hms.modules.billing.api import router\n"
        "from hms.services.app import create_service_app\n"
        "from hms.modules.admissions import events\n"
        "from hms import main\n"
        "from hms.services.http_directory import HttpDirectory\n"
        "from ..modules.patients import public\n"
    )
    (tmp_path / "app.py").write_text(
        "import hms.modules.audit.service\nfrom hms.services.http_directory import HttpDirectory\n"
    )
    (tmp_path / "http_directory.py").write_text("from hms.services.app import create_service_app\n")
    (tmp_path / "billing").mkdir()
    (tmp_path / "billing" / "extra.py").write_text(
        "from hms.modules.billing import service\nfrom hms.modules.audit import service\n"
    )

    assert find_service_violations(tmp_path) == [
        "app.py:1 imports hms.modules.audit.service",
        "billing/extra.py:2 imports hms.modules.audit.service",
        "billing.py:3 imports hms.modules.admissions.events",
        "billing.py:4 imports hms.main",
        "billing.py:5 imports hms.services.http_directory.HttpDirectory",
        "billing.py:6 imports ..modules.patients.public",
        "http_directory.py:1 imports hms.services.app.create_service_app",
    ]
