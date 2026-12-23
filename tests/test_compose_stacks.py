"""What compose.yaml must hold beyond the budget: one gateway, least privilege, one billing
worker, time to stop, and a broker that keeps its messages."""

import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE: dict[str, dict] = yaml.safe_load((ROOT / "compose.yaml").read_text())
SERVICES: dict[str, dict] = COMPOSE["services"]

API_SERVICES = ("patients", "scheduling", "admissions", "billing", "audit")
# container -> the service whose database it uses
DATABASE_OF = {name: name for name in API_SERVICES} | {
    "billing-worker": "billing",
    "ms-audit-worker": "audit",
}
MS_CONTAINERS = {*DATABASE_OF, "rabbitmq", "ms-gateway"}
# Containers running an outbox relay or a consumer: stopping those takes up to about 20 s.
SLOW_TO_STOP = [*DATABASE_OF, "monolith-async", "audit-worker"]


def in_profile(profile: str) -> dict[str, dict]:
    return {n: d for n, d in SERVICES.items() if profile in d.get("profiles", [])}


def test_the_ms_profile_is_the_five_services_their_workers_broker_and_gateway():
    assert set(in_profile("ms")) == MS_CONTAINERS


@pytest.mark.parametrize(
    ("profile", "config"), [("m-sync", "m.conf"), ("m-async", "m.conf"), ("ms", "ms.conf")]
)
def test_each_profile_has_exactly_one_gateway_on_port_8100(profile, config):
    gateways = [
        d for d in in_profile(profile).values() if "127.0.0.1:8100:80" in d.get("ports", [])
    ]

    assert len(gateways) == 1
    assert gateways[0]["volumes"] == [
        f"./docker/gateway/{config}:/etc/nginx/conf.d/default.conf:ro"
    ]


def test_only_the_gateway_publishes_an_application_port():
    published = [n for n, d in in_profile("ms").items() if d.get("ports")]
    assert sorted(published) == ["ms-gateway", "rabbitmq"]


@pytest.mark.parametrize(("container", "service"), DATABASE_OF.items())
def test_each_container_gets_only_its_own_database_and_role(container, service):
    environment = SERVICES[container]["environment"]
    role = f"hms_{service}"

    assert environment["HMS_DATABASE_URL"] == (
        f"postgresql+psycopg://{role}:{role}_local_dev@db:5432/{role}"
    )
    databases = [v for v in environment.values() if str(v).startswith("postgresql")]
    assert databases == [environment["HMS_DATABASE_URL"]]
    assert environment["HMS_RABBITMQ_URL"] == "amqp://hms:hms_local_dev@rabbitmq:5672/"
    assert "env_file" not in SERVICES[container]


def test_only_patients_and_scheduling_mount_the_synthea_folder():
    mounting = {
        name
        for name in DATABASE_OF
        if any("/synthea" in volume for volume in SERVICES[name].get("volumes", []))
    }
    assert mounting == {"patients", "scheduling"}


@pytest.mark.parametrize("name", API_SERVICES)
def test_each_api_service_runs_its_own_app_with_one_worker(name):
    command = SERVICES[name]["command"]

    assert command[:2] == ["uvicorn", f"hms.services.{name}:create_app"]
    assert command[command.index("--workers") + 1] == "1"


def test_the_workers_run_their_consumers():
    assert SERVICES["billing-worker"]["command"] == ["python", "-m", "hms.worker", "billing"]
    assert SERVICES["ms-audit-worker"]["command"] == ["python", "-m", "hms.worker", "audit"]


def test_there_is_exactly_one_billing_worker():
    """A second one could take a discharge before the first has handled its admission."""
    workers = [
        n for n, d in SERVICES.items() if d.get("command", [])[-2:] == ["hms.worker", "billing"]
    ]
    assert workers == ["billing-worker"]
    deploy = SERVICES["billing-worker"]["deploy"]
    assert deploy.get("replicas", 1) == 1
    assert "scale" not in SERVICES["billing-worker"]


@pytest.mark.parametrize("name", SLOW_TO_STOP)
def test_docker_waits_long_enough_for_relays_and_workers_to_stop(name):
    grace = SERVICES[name]["stop_grace_period"]

    assert grace.endswith("s")
    assert int(grace.removesuffix("s")) >= 25


def test_a_recreated_broker_finds_its_messages_again():
    """Events in the broker are already marked as sent, so nothing would send them again.
    RabbitMQ names its data folder after the hostname, by default the container's id."""
    broker = SERVICES["rabbitmq"]

    assert broker["hostname"] == "rabbitmq"
    assert broker["volumes"] == ["rabbitmqdata:/var/lib/rabbitmq"]
    assert "rabbitmqdata" in COMPOSE["volumes"]


def test_the_default_synthea_folder_is_in_the_repository_and_ignored_by_git():
    mounts = {
        volume
        for service in SERVICES.values()
        for volume in service.get("volumes", [])
        if ":/synthea" in volume
    }
    assert mounts == {"${SYNTHEA_DIR:-./output/fhir}:/synthea:ro"}
    default = re.search(r":-(.*?)\}", mounts.pop()).group(1)

    ignored = subprocess.run(
        ["git", "check-ignore", "-q", f"{default}/patient.json"], cwd=ROOT, check=False
    )
    assert ignored.returncode == 0
