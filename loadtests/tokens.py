"""Access tokens of the demo users, renewed before they expire.

Shared by the Locust file and the end-to-end suite. Only the synthetic users of
docker/keycloak/hms-realm.json, in the local demo realm. Tokens are never logged.
"""

import threading
import time

import httpx

KEYCLOAK_TOKEN_URL = "http://127.0.0.1:8080/realms/hms/protocol/openid-connect/token"
DEMO_PASSWORD = "hms-demo"  # local, synthetic-only demo realm
TOKEN_REFRESH_SECONDS = 240  # access tokens live 300 s

STAFF = {
    "receptionist": "reception.rita",
    "nurse": "nurse.joy",
    "doctor": "dr.ali",
    "admin": "admin.sam",
    "billing": "billing.bea",
    "auditor": "auditor.ana",
}


class Tokens:
    """One token per demo user, refreshed before it expires."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def header(self, role: str) -> dict[str, str]:
        username = STAFF[role]
        with self._lock:
            token, fetched_at = self._cache.get(username, ("", float("-inf")))
            if time.monotonic() - fetched_at > TOKEN_REFRESH_SECONDS:
                response = httpx.post(
                    KEYCLOAK_TOKEN_URL,
                    data={
                        "grant_type": "password",
                        "client_id": "hms-web",
                        "username": username,
                        "password": DEMO_PASSWORD,
                    },
                    timeout=10,
                )
                response.raise_for_status()
                token = response.json()["access_token"]
                self._cache[username] = (token, time.monotonic())
        return {"Authorization": f"Bearer {token}"}


TOKENS = Tokens()
