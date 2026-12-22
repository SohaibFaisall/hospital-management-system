"""`loadtests/tokens.py`: the demo users' access tokens, shared by Locust and the e2e suite."""

import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "loadtests"))

import tokens  # noqa: E402


@pytest.fixture
def keycloak(monkeypatch):
    """Answers each password grant with a new token. `clock` is what the module calls now."""
    state = {"clock": 1000.0, "users": [], "status": 200}

    def post(url, data, timeout):
        state["users"].append(data["username"])
        return httpx.Response(
            state["status"],
            json={"access_token": f"secret-{len(state['users'])}"},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(tokens.time, "monotonic", lambda: state["clock"])
    return state


def test_a_token_is_kept_and_renewed_before_it_expires(keycloak):
    store = tokens.Tokens()

    first = store.header("nurse")
    keycloak["clock"] += tokens.TOKEN_REFRESH_SECONDS - 1
    assert store.header("nurse") == first
    keycloak["clock"] += 2
    renewed = store.header("nurse")

    assert renewed != first
    assert tokens.TOKEN_REFRESH_SECONDS < 300  # the realm's access token lifespan
    assert keycloak["users"] == ["nurse.joy", "nurse.joy"]


def test_the_first_token_is_fetched_even_just_after_the_machine_booted(keycloak):
    keycloak["clock"] = 5.0  # time.monotonic() counts from boot

    assert tokens.Tokens().header("doctor") == {"Authorization": "Bearer secret-1"}


def test_every_role_is_a_demo_user_of_the_realm(keycloak):
    import json

    realm = Path(__file__).resolve().parents[1] / "docker" / "keycloak" / "hms-realm.json"
    users = {
        user["username"]: user["realmRoles"]
        for user in json.loads(realm.read_text(encoding="utf-8"))["users"]
    }

    assert {role: users[name] for role, name in tokens.STAFF.items()} == {
        role: [role] for role in tokens.STAFF
    }
    assert set(tokens.STAFF) == {
        "receptionist",
        "nurse",
        "doctor",
        "admin",
        "billing",
        "auditor",
    }


def test_a_refused_login_raises_without_a_token_in_the_message(keycloak):
    store = tokens.Tokens()
    store.header("nurse")
    keycloak["status"] = 401
    keycloak["clock"] += 1000

    with pytest.raises(httpx.HTTPStatusError) as refused:
        store.header("nurse")

    assert "secret-" not in str(refused.value)
