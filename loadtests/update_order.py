"""Update a running stack to a feature one process at a time, and record what breaks.

    python loadtests/update_order.py --out loadtests/results/<name> 2-ms-workers-first ...
    python loadtests/update_order.py --out loadtests/results/<name> --summary

Needs four images, built from commits: `hms:effort-base` (which must also be tagged `hms:dev`)
and `hms:effort-1` to `hms:effort-3`, one per feature branch. See "Change effort" in README.md.

Each scenario starts on fresh databases (prepare_stack.py) with every process on the old
image. Then it takes its steps in order: migrate a database, update a process or stop one.
Before the first step and after each one, a few requests go through the gateway, and the run
looks for failed requests, dead letters, events without an audit entry and wrong invoices.
Requests are sent only once an updated process is ready: the seconds in which it restarts are
not part of this comparison.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import httpx
import pika
import prepare_stack
import stack
from tokens import TOKENS

from hms.shared import topology

ROOT = Path(__file__).resolve().parent
GATEWAY = prepare_stack.GATEWAY
NORMAL_STAY = 25_000 + 40_000  # admission fee and one day in a general ward, in pence
EMERGENCY_FEE = 15_000
SETTLE_SECONDS = 30.0  # for billing and audit; they need well under 1 s when all is well
READY_SECONDS = 120.0
CONSUMES = {
    "billing-worker": topology.BILLING_QUEUE.name,
    "ms-audit-worker": topology.AUDIT_QUEUE.name,
    "audit-worker": topology.AUDIT_QUEUE.name,
}
DEAD_QUEUES = tuple(queue.dead_name for queue in topology.QUEUES)


class Step(NamedTuple):
    action: str  # migrate, update or stop
    process: str

    def __str__(self) -> str:
        return f"{self.action} {self.process}"


class Scenario(NamedTuple):
    feature: int
    version: str
    steps: tuple[Step, ...]


def steps(*lines: str) -> tuple[Step, ...]:
    return tuple(Step(*line.split()) for line in lines)


SCENARIOS = {
    "1-ms": Scenario(1, "ms", steps("migrate patients", "update patients")),
    "2-ms-workers-first": Scenario(
        2,
        "ms",
        steps(
            "migrate billing",
            "migrate admissions",
            "update billing-worker",
            "update ms-audit-worker",
            "update admissions",
        ),
    ),
    "2-ms-admissions-first": Scenario(
        2,
        "ms",
        steps(
            "migrate billing",
            "migrate admissions",
            "update admissions",
            "update billing-worker",
            "update ms-audit-worker",
        ),
    ),
    "2-ms-tariff-last": Scenario(
        2,
        "ms",
        steps(
            "migrate admissions",
            "update billing-worker",
            "update ms-audit-worker",
            "update admissions",
            "migrate billing",
        ),
    ),
    "2-m-async-worker-first": Scenario(
        2,
        "m-async",
        steps("migrate monolith-async", "update audit-worker", "update monolith-async"),
    ),
    "2-m-async-monolith-first": Scenario(
        2,
        "m-async",
        steps("migrate monolith-async", "update monolith-async", "update audit-worker"),
    ),
    "3-ms-admissions-first": Scenario(
        3, "ms", steps("update admissions", "update scheduling", "stop admissions")
    ),
    "3-ms-scheduling-first": Scenario(3, "ms", steps("update scheduling", "update admissions")),
}

# The processes that receive a feature's new field: once updated, they must not ignore it.
OWNERS = {1: {"patients"}, 2: {"admissions", "monolith-async"}}


# --- what a step is judged by ------------------------------------------------------------


@dataclass(frozen=True)
class Request:
    name: str
    status: int
    expected: int


@dataclass(frozen=True)
class Bill:
    name: str
    expected: int
    actual: int | None  # None: no invoice


@dataclass(frozen=True)
class Observation:
    requests: list[Request]
    dead_letters: dict[str, int]  # new ones, by queue
    unaudited: int  # new events without an audit entry
    bills: list[Bill]
    ignored: list[str]  # new fields that a process still ignores after its update


def outcome(seen: Observation) -> list[str]:
    """What went wrong, in words. Empty if nothing did."""
    problems = [
        f"{r.name} answered {r.status} instead of {r.expected}"
        for r in seen.requests
        if r.status != r.expected
    ]
    problems += [f"{n} dead letters in {queue}" for queue, n in seen.dead_letters.items() if n]
    if seen.unaudited:
        problems.append(f"{seen.unaudited} events without an audit entry")
    for bill in seen.bills:
        if bill.actual is None:
            problems.append(f"{bill.name} has no invoice")
        elif bill.actual != bill.expected:
            problems.append(f"{bill.name} billed {bill.actual} instead of {bill.expected}")
    problems += [f"the updated process ignores the {field}" for field in seen.ignored]
    return problems


def bill_for(admitted: dict[str, Any]) -> int:
    """What a stay owes, from the answer to the admission: a process that does not know the
    emergency flag ignores it, and then nothing more is owed."""
    return NORMAL_STAY + (EMERGENCY_FEE if admitted.get("emergency") else 0)


# --- the hospital's staff ----------------------------------------------------------------


class Staff:
    """Sends the feature's requests and keeps their status codes."""

    def __init__(self) -> None:
        self.client = httpx.Client(base_url=GATEWAY, timeout=30, trust_env=False)
        self.requests: list[Request] = []

    def send(self, name: str, expected: int, role: str, path: str, body: Any = None) -> dict:
        headers = TOKENS.header(role)
        if body is None:
            response = self.client.get(path, headers=headers)
        else:
            response = self.client.post(path, headers=headers, json=body)
        self.requests.append(Request(name, response.status_code, expected))
        return response.json() if response.is_success else {}

    def patient(self, **extra: str) -> dict:
        person = {"given_name": "Synthetic", "family_name": f"Update{uuid.uuid4().hex[:12]}"}
        body = person | {"birth_date": "1980-01-01", "gender": "female"} | extra
        return self.send("register", 201, "receptionist", "/patients", body)

    def bed(self) -> str:
        ward = {"code": uuid.uuid4().hex[:8], "name": "Update test", "ward_type": "general"}
        ward_id = self.send("add ward", 201, "admin", "/wards", ward)["id"]
        return self.send("add bed", 201, "admin", f"/wards/{ward_id}/beds", {"label": "B1"})["id"]

    def admit(self, name: str, **extra: bool) -> dict:
        body = {"patient_id": self.patient()["id"], "bed_id": self.bed(), "reason": "Synthetic"}
        return self.send(name, 201, "doctor", "/admissions", body | extra)


class Checks:
    """One feature's requests, repeated after every step."""

    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self.staff = Staff()
        self.round = 0
        self.updated: set[str] = set()
        self.notes: list[str] = []
        self.ignored: list[str] = []
        if scenario.feature == 3:
            self.inpatient = self.staff.admit("admit")["patient_id"]
            doctor = {"full_name": "Dr Synthetic", "specialty": "General"}
            sent = self.staff.send("add practitioner", 201, "admin", "/practitioners", doctor)
            self.practitioner = sent["id"]

    def run(self) -> list[tuple[str, dict]]:
        """Send the round's requests. Returns the finished stays: (name, admission)."""
        self.round += 1
        self.notes, self.ignored = [], []
        return (self.contacts, self.stays, self.bookings)[self.scenario.feature - 1]()

    def note(self, field: str, fate: str) -> None:
        self.notes.append(f"{field} {fate}")
        if fate == "ignored" and OWNERS[self.scenario.feature] & self.updated:
            self.ignored.append(field)

    def contacts(self) -> list[tuple[str, dict]]:
        contact = {
            "emergency_contact_name": "Synthetic Contact",
            "emergency_contact_phone": "+44 20 7946 0000",
        }
        for extra in ({}, contact):
            patient = self.staff.patient(**extra)
            if patient:
                path = f"/patients/{patient['id']}"
                record = self.staff.send("read patient", 200, "doctor", path)
                if extra:
                    kept = all(record.get(key) == value for key, value in extra.items())
                    self.note("contact", "returned" if kept else "ignored")
        return []

    def stays(self) -> list[tuple[str, dict]]:
        finished = []
        for name, extra in (("normal stay", {}), ("emergency stay", {"emergency": True})):
            admitted = self.staff.admit(f"admit ({name})", **extra)
            if admitted:
                path = f"/admissions/{admitted['id']}/discharge"
                self.staff.send("discharge", 200, "doctor", path, {"disposition": "home"})
                finished.append((name, admitted))
                if extra:
                    known = "stored" if admitted.get("emergency") else "ignored"
                    self.note("emergency flag", known)
        return finished

    def bookings(self) -> list[tuple[str, dict]]:
        # The rule exists once `scheduling` is updated. Nothing else may change.
        rule = 409 if "scheduling" in self.updated else 201
        start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=30, hours=self.round)
        for name, patient_id, expected, minutes in (
            ("book", self.staff.patient()["id"], 201, 0),
            ("book a patient in hospital", self.inpatient, rule, 30),
        ):
            body = {
                "patient_id": patient_id,
                "practitioner_id": self.practitioner,
                "start_at": (start + timedelta(minutes=minutes)).isoformat(),
                "reason": "Synthetic check-up",
            }
            self.staff.send(name, expected, "receptionist", "/appointments", body)
        return []


# --- the stack ---------------------------------------------------------------------------


def override(images: dict[str, str]) -> str:
    """A second Compose file that sets the image of the updated processes, and nothing else."""
    return json.dumps({"services": {name: {"image": image} for name, image in images.items()}})


def queue_state(name: str) -> tuple[int, int]:
    """(messages ready, consumers)."""
    connection = pika.BlockingConnection(pika.URLParameters(prepare_stack.BROKER_URL))
    try:
        state = connection.channel().queue_declare(name, passive=True).method
        return state.message_count, state.consumer_count
    finally:
        connection.close()


def image_id(image: str) -> str:
    result = stack.docker("image", "inspect", image, "--format", "{{.Id}}", timeout=60)
    if result.returncode != 0:
        raise SystemExit(f"There is no image {image}: build it first.")
    return result.stdout.strip()


class Rollout:
    def __init__(self, name: str) -> None:
        self.name = name
        self.scenario = SCENARIOS[name]
        self.image = f"hms:effort-{self.scenario.feature}"
        self.images: dict[str, str] = {}  # of the processes updated so far
        self.query = stack.Postgres()
        self.seen_dead = dict.fromkeys(DEAD_QUEUES, 0)
        self.seen_unaudited: set[str] = set()

    def compose(self, images: dict[str, str], *args: str) -> str:
        with tempfile.TemporaryDirectory() as folder:
            second = Path(folder) / "override.json"
            second.write_text(override(images), encoding="utf-8")
            files = ("-f", str(stack.REPO / "compose.yaml"), "-f", str(second))
            return stack.compose(*files, "--profile", self.scenario.version, *args)

    def take(self, step: Step) -> None:
        if step.action == "migrate":
            alembic = ["alembic", "upgrade", "head"]
            if self.scenario.version == "ms":
                service = ("-c", "alembic_services.ini", "-x", f"service={step.process}")
                alembic = ["alembic", *service, "upgrade", "head"]
            run = ("run", "--rm", "--no-deps", "-T", step.process, *alembic)
            self.compose({step.process: self.image}, *run)
        elif step.action == "update":
            self.images[step.process] = self.image
            self.compose(self.images, "up", "-d", "--no-deps", "--no-build", step.process)
            self.wait_ready(step.process)
        else:
            self.compose(self.images, "stop", step.process)

    def wait_ready(self, process: str) -> None:
        if process in CONSUMES:
            deadline = time.monotonic() + READY_SECONDS
            while queue_state(CONSUMES[process])[1] == 0:
                if time.monotonic() >= deadline:
                    raise SystemExit(f"{process} does not read its queue")
                time.sleep(1)
        else:
            for url in prepare_stack.VERSIONS[self.scenario.version].health:
                prepare_stack.wait_healthy(url)
            prepare_stack.warm_up_services()  # it has no signing keys yet

    def running_images(self) -> dict[str, str]:
        """What every application process really runs."""
        names = {image_id(image): image for image in ("hms:effort-base", self.image)}
        info = stack.stack_info(self.scenario.version)
        gateways = stack.GATEWAYS
        return {
            c["service"]: names.get(c["image_id"], c["image"])
            for c in info["containers"]
            if c["service"] in stack.APP_SERVICES[self.scenario.version]
            and c["service"] not in gateways
        }

    def unaudited(self) -> set[str]:
        where = stack.databases(self.scenario.version)
        published: set[str] = set()
        for database in where.outbox:
            published |= {row[0] for row in self.query(database, "SELECT event_id FROM outbox")}
        audited = {row[0] for row in self.query(where.audit, "SELECT event_id FROM audit_log")}
        return published - audited - self.seen_unaudited

    def bills(self, staff: Staff, stays: list[tuple[str, dict]]) -> list[Bill]:
        bills = []
        for name, admitted in stays:
            path = f"/billing/accounts?patient_id={admitted['patient_id']}"
            accounts = staff.client.get(path, headers=TOKENS.header("billing")).json()
            invoiced = [a["total_minor"] for a in accounts if a["status"] == "invoiced"]
            bills.append(Bill(name, bill_for(admitted), invoiced[0] if invoiced else None))
        return bills

    def observe(self, checks: Checks) -> dict[str, Any]:
        checks.staff.requests.clear()
        stays = checks.run()
        deadline = time.monotonic() + SETTLE_SECONDS
        while True:
            bills, unaudited = self.bills(checks.staff, stays), self.unaudited()
            waiting = unaudited or any(bill.actual is None for bill in bills)
            if not waiting or time.monotonic() >= deadline:
                break
            time.sleep(1)
        depth = {queue: queue_state(queue)[0] for queue in DEAD_QUEUES}
        dead = {queue: depth[queue] - self.seen_dead[queue] for queue in DEAD_QUEUES}
        self.seen_dead, self.seen_unaudited = depth, self.seen_unaudited | unaudited
        seen = Observation(list(checks.staff.requests), dead, len(unaudited), bills, checks.ignored)
        return asdict(seen) | {"notes": checks.notes, "problems": outcome(seen)}

    def run(self) -> dict[str, Any]:
        """Only on a stack that prepare_stack.py has just prepared."""
        checks = Checks(self.scenario)
        record = []
        for step in (None, *self.scenario.steps):
            if step is not None:
                self.take(step)
                if step.action == "update":
                    checks.updated.add(step.process)
            label = str(step) if step else "start: everything old"
            result = {"step": label, "images": self.running_images()} | self.observe(checks)
            record.append(result)
            print(f"{self.name}: {label}: {result['problems'] or 'no problems'}", flush=True)
        self.query.close()
        return {
            "scenario": self.name,
            "feature": self.scenario.feature,
            "version": self.scenario.version,
            "finished": datetime.now(UTC).isoformat(timespec="seconds"),
            "steps": record,
        }


# --- the report --------------------------------------------------------------------------


def summary(runs: list[dict[str, Any]]) -> str:
    lines = ["# Update order", "", "Written by `loadtests/update_order.py --summary`.", ""]
    for run in runs:
        lines += [
            f"## `{run['scenario']}` (feature {run['feature']}, {run['version']})",
            "",
            "| After | Requests as expected | Dead letters | Not audited | Problems |",
            "|---|---:|---:|---:|---|",
        ]
        for step in run["steps"]:
            good = sum(r["status"] == r["expected"] for r in step["requests"])
            told = "; ".join([*step["problems"], *(f"({note})" for note in step["notes"])])
            lines.append(
                f"| {step['step']} | {good} of {len(step['requests'])} "
                f"| {sum(step['dead_letters'].values())} | {step['unaudited']} | {told or '-'} |"
            )
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("scenarios", nargs="*", metavar="scenario", help=", ".join(SCENARIOS))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", action="store_true", help="only write summary.md again")
    args = parser.parse_args()
    if unknown := set(args.scenarios) - set(SCENARIOS):
        parser.error(f"unknown scenario: {', '.join(sorted(unknown))}")
    if args.scenarios and image_id("hms:dev") != image_id("hms:effort-base"):
        raise SystemExit("hms:dev is not hms:effort-base: the stack would not start on the base.")

    args.out.mkdir(parents=True, exist_ok=True)
    for name in args.scenarios:
        version = SCENARIOS[name].version
        prepare = [sys.executable, str(ROOT / "prepare_stack.py"), "--version", version]
        subprocess.run(prepare, check=True)
        result = json.dumps(Rollout(name).run(), indent=2)
        (args.out / f"{name}.json").write_text(result + "\n", encoding="utf-8", newline="\n")
    files = [args.out / f"{name}.json" for name in SCENARIOS]
    runs = [json.loads(f.read_text(encoding="utf-8")) for f in files if f.exists()]
    (args.out / "summary.md").write_text(summary(runs), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
