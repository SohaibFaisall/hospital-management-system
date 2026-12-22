"""Import synthetic patients and practitioners from Synthea FHIR R4 bundles.

    python -m hms.tools.synthea_import path/to/synthea/output/fhir
    python -m hms.tools.synthea_import --service patients path/to/synthea/output/fhir

Records go through the same service layer as the API, so they are validated,
duplicate-checked and audited exactly like a receptionist's registration.

With `--service`, the records go into that service's own database and their events into
its outbox, as when the service registers them itself. HMS_DATABASE_URL must then name a
database ending in `_<service>`.

Privacy by design (ADR-0004): a Patient resource is imported only if it carries
Synthea's own identifier. Anything else, such as a FHIR export from a real
hospital system, is refused, even when it's well-formed.
"""

import argparse
import json
import re
import sys
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from hms.config import Settings
from hms.main import LocalDirectory, create_event_bus
from hms.modules.patients.schemas import PatientCreate
from hms.modules.patients.service import PatientService
from hms.modules.scheduling.schemas import PractitionerCreate
from hms.modules.scheduling.service import SchedulingService
from hms.services.app import create_service_bus, require_own_database
from hms.shared.db import Database
from hms.shared.errors import ConflictError
from hms.shared.events import EventBus

SYNTHEA_IDENTIFIER_SYSTEM = "https://github.com/synthetichealth/synthea"
IMPORT_ACTOR = "import.synthea"
DEFAULT_SPECIALTY = "General practice"
ONLY_CHOICES = ("patients", "practitioners")
SERVICE_RECORDS = {"patients": "patients", "scheduling": "practitioners"}  # what each owns
TRAILING_DIGITS = re.compile(r"\d+$")  # Synthea makes names unique: "Amina123"


@dataclass
class ImportReport:
    files: int = 0
    patients_imported: int = 0
    practitioners_imported: int = 0
    skipped: Counter[str] = field(default_factory=Counter)
    problems: list[str] = field(default_factory=list)
    seconds: float = 0.0
    parse_seconds: float = 0.0  # reading JSON: Synthea files hold whole life histories

    def skip(self, reason: str, detail: str | None = None) -> None:
        self.skipped[reason] += 1
        if detail and len(self.problems) < 20:
            self.problems.append(detail)

    def summary(self) -> str:
        register_seconds = self.seconds - self.parse_seconds
        rate = self.patients_imported / register_seconds if register_seconds > 0 else 0.0
        lines = [
            f"Files read:              {self.files}",
            f"Patients imported:       {self.patients_imported}",
            f"Time:                    {self.seconds:.1f}s total, {self.parse_seconds:.1f}s reading"
            f" files, {register_seconds:.1f}s registering ({rate:.0f} patients/s)",
            f"Practitioners imported:  {self.practitioners_imported}",
        ]
        lines += [f"Skipped, {reason}: {count}" for reason, count in sorted(self.skipped.items())]
        lines += [f"  - {problem}" for problem in self.problems]
        return "\n".join(lines)


# --- FHIR -> HMS mapping (pure functions) -------------------------------------


def is_synthea_patient(resource: dict[str, Any]) -> bool:
    return any(
        identifier.get("system") == SYNTHEA_IDENTIFIER_SYSTEM
        for identifier in resource.get("identifier", [])
    )


def _official_name(resource: dict[str, Any]) -> dict[str, Any]:
    names = resource.get("name") or [{}]
    return next((n for n in names if n.get("use") == "official"), names[0])


def _clean(name_part: str) -> str:
    return TRAILING_DIGITS.sub("", name_part).strip()


def patient_from_fhir(resource: dict[str, Any]) -> PatientCreate:
    """Map a FHIR R4 Patient to our registration model. Raises ValidationError."""
    name = _official_name(resource)
    phone = next(
        (t.get("value") for t in resource.get("telecom", []) if t.get("system") == "phone"),
        None,
    )
    return PatientCreate(
        given_name=_clean((name.get("given") or [""])[0]),
        family_name=_clean(name.get("family", "")),
        birth_date=resource.get("birthDate"),
        gender=resource.get("gender", "unknown"),
        phone=phone,
    )


def practitioner_from_fhir(resource: dict[str, Any]) -> PractitionerCreate:
    name = _official_name(resource)
    prefix = " ".join(name.get("prefix", [])) or "Dr."
    given = " ".join(_clean(g) for g in name.get("given", []))
    full_name = " ".join(part for part in (prefix, given, _clean(name.get("family", ""))) if part)
    return PractitionerCreate(full_name=full_name, specialty=DEFAULT_SPECIALTY)


def resources(bundle: dict[str, Any], resource_type: str) -> Iterator[dict[str, Any]]:
    for entry in bundle.get("entry", []):
        resource = entry.get("resource", {})
        if resource.get("resourceType") == resource_type:
            yield resource


# --- Import -------------------------------------------------------------------


class SyntheaImporter:
    def __init__(
        self,
        database: Database,
        bus: EventBus,
        include_deceased: bool = False,
        only: str | None = None,
    ):
        if only not in (None, *ONLY_CHOICES):
            raise ValueError(f"only must be one of {ONLY_CHOICES}, got {only!r}")
        self.database = database
        self.bus = bus
        self.include_deceased = include_deceased
        self.only = only  # None imports both kinds; microservices load each into its own database

    def run(self, source: Path, limit: int | None = None) -> ImportReport:
        report = ImportReport()
        started = time.perf_counter()
        files = sorted(source.glob("*.json")) if source.is_dir() else [source]
        if self.only == "practitioners":
            # Synthea keeps practitioners in their own files; don't parse every patient's history.
            practitioner_files = [f for f in files if f.name.startswith("practitioner")]
            files = practitioner_files or files

        # Practitioners first, so later tools can book appointments with them.
        for path in sorted(files, key=lambda p: not p.name.startswith("practitioner")):
            if limit is not None and report.patients_imported >= limit:
                break
            report.files += 1
            parse_started = time.perf_counter()
            try:
                bundle = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                report.skip("unreadable file", f"{path.name}: {exc}")
                continue
            finally:
                report.parse_seconds += time.perf_counter() - parse_started
            # One transaction per file: a Synthea file holds one patient's whole record.
            with self.database.session_factory.begin() as session:
                if self.only != "patients":
                    self._import_practitioners(session, bundle, report)
                if self.only != "practitioners":
                    self._import_patients(session, bundle, report, path.name)

        report.seconds = time.perf_counter() - started
        return report

    def _import_patients(
        self, session: Session, bundle: dict[str, Any], report: ImportReport, source: str
    ) -> None:
        service = PatientService(session, self.bus, IMPORT_ACTOR)
        for resource in resources(bundle, "Patient"):
            if not is_synthea_patient(resource):
                report.skip("not Synthea data (refused)", f"{source}: no Synthea identifier")
                continue
            if resource.get("deceasedDateTime") and not self.include_deceased:
                report.skip("deceased")
                continue
            try:
                data = patient_from_fhir(resource)
            except ValidationError as exc:
                first = exc.errors()[0]
                report.skip("invalid", f"{source}: {first['loc']} {first['msg']}")
                continue
            try:
                with session.begin_nested():  # a duplicate mustn't undo the rest of the file
                    service.register(data)
            except ConflictError:
                report.skip("possible duplicate")
                continue
            report.patients_imported += 1

    def _import_practitioners(
        self, session: Session, bundle: dict[str, Any], report: ImportReport
    ) -> None:
        practitioners = list(resources(bundle, "Practitioner"))
        if not practitioners:
            return
        service = SchedulingService(session, self.bus, IMPORT_ACTOR, LocalDirectory())
        known = {p.full_name for p in service.list_practitioners()}
        for resource in practitioners:
            try:
                data = practitioner_from_fhir(resource)
            except ValidationError:
                report.skip("invalid practitioner")
                continue
            if data.full_name in known:
                report.skip("practitioner already exists")
                continue
            service.add_practitioner(data)
            known.add(data.full_name)
            report.practitioners_imported += 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("source", type=Path, help="Synthea output/fhir folder, or one bundle")
    parser.add_argument("--limit", type=int, help="stop after importing this many patients")
    parser.add_argument("--include-deceased", action="store_true")
    parser.add_argument(
        "--only", choices=ONLY_CHOICES, help="import just this kind of record (default: both)"
    )
    parser.add_argument(
        "--service",
        choices=tuple(SERVICE_RECORDS),
        help="import into this service's database, only the records it owns (microservices)",
    )
    args = parser.parse_args(argv)
    only = args.only
    if args.service:
        only = SERVICE_RECORDS[args.service]
        if args.only not in (None, only):
            parser.error(f"--service {args.service} imports only {only}, not {args.only}")

    if not args.source.exists():
        print(f"Not found: {args.source}", file=sys.stderr)
        return 2
    settings = Settings()
    if args.service:
        try:
            require_own_database(settings.database_url, args.service)
        except ValueError as refusal:
            parser.error(str(refusal))
    bus = create_service_bus(args.service) if args.service else create_event_bus(settings)
    importer = SyntheaImporter(Database(settings.database_url), bus, args.include_deceased, only)
    print(importer.run(args.source, args.limit).summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
