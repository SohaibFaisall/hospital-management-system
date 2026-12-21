"""The application tier gets the same CPU and memory budget in every deployment profile.

The architecture comparison is only fair if the monolith and the microservices run on equal
hardware, so the budget is checked from compose.yaml rather than trusted. `db` and `keycloak`
are shared infrastructure with their own fixed limits and are not part of the application tier.
"""

from pathlib import Path

import pytest
import yaml

COMPOSE = yaml.safe_load((Path(__file__).resolve().parents[1] / "compose.yaml").read_text())
SERVICES: dict[str, dict] = COMPOSE["services"]
SHARED_INFRASTRUCTURE = {"db", "keycloak"}
APP_TIER_BUDGET = (3.0, 2048)  # CPUs, MB


def limits(service: str) -> tuple[float, int]:
    resources = SERVICES[service]["deploy"]["resources"]["limits"]
    memory = str(resources["memory"])
    assert memory.endswith("M"), f"{service}: give memory in M units, got {memory}"
    return float(resources["cpus"]), int(memory.removesuffix("M"))


def services_in(profile: str) -> list[str]:
    return [
        name
        for name, definition in SERVICES.items()
        if name not in SHARED_INFRASTRUCTURE and profile in definition.get("profiles", [])
    ]


def app_tier(profile: str) -> tuple[float, int]:
    totals = [limits(name) for name in services_in(profile)]
    return round(sum(cpus for cpus, _ in totals), 2), sum(mb for _, mb in totals)


@pytest.mark.parametrize("profile", ["m-sync", "m-async", "ms"])
def test_application_tier_budget_is_equal(profile):
    if set(services_in(profile)) <= {"rabbitmq"}:
        pytest.skip(f"profile {profile} has no application services yet")
    assert app_tier(profile) == APP_TIER_BUDGET


def test_every_service_but_shared_infrastructure_declares_profiles():
    # A service without `profiles` starts in every profile and would escape the budget.
    missing = [
        name
        for name, definition in SERVICES.items()
        if name not in SHARED_INFRASTRUCTURE and not definition.get("profiles")
    ]
    assert missing == []


def test_the_broker_profile_is_only_the_broker():
    assert services_in("broker") == ["rabbitmq"]


def test_shared_infrastructure_limits():
    assert limits("db") == (1.0, 1024)
    assert limits("keycloak") == (1.0, 1024)
