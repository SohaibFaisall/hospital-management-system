"""The broker tests work in a RabbitMQ vhost of their own, never in the live stack's `/`."""

from urllib.parse import urlsplit

import httpx
import pytest

from tests import broker
from tests.broker import LOGIN, MANAGEMENT_API, VhostUnavailable, private_vhost

LIVE_URL = "amqp://hms:hms_local_dev@127.0.0.1:5672/"


def test_without_the_management_api_there_is_a_clear_reason_and_no_url():
    used = []

    with (
        pytest.raises(VhostUnavailable, match="management API at http://127.0.0.1:9/api"),
        private_vhost(LIVE_URL, api="http://127.0.0.1:9/api") as url,
    ):
        used.append(url)

    assert used == []  # in particular, not the live vhost


def test_the_vhost_is_deleted_even_if_the_permissions_call_fails(monkeypatch):
    calls = []

    def answer(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(500 if "/permissions/" in request.url.path else 204)

    real_client = httpx.Client
    monkeypatch.setattr(
        broker.httpx,
        "Client",
        lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(answer)),
    )

    with pytest.raises(VhostUnavailable), private_vhost(LIVE_URL):
        pytest.fail("no URL may be handed out")

    created = [path for method, path in calls if method == "PUT" and "/vhosts/" in path]
    assert calls[-1] == ("DELETE", created[0])


def test_the_tests_get_a_vhost_of_their_own(rabbitmq_url):
    assert urlsplit(rabbitmq_url).path.startswith("/hms_test_")


def test_the_vhost_is_removed_afterwards(rabbitmq_url):
    with private_vhost(rabbitmq_url) as url:
        name = urlsplit(url).path.lstrip("/")
        with httpx.Client(base_url=MANAGEMENT_API, auth=LOGIN, trust_env=False) as api:
            assert api.get(f"/vhosts/{name}").status_code == 200

    with httpx.Client(base_url=MANAGEMENT_API, auth=LOGIN, trust_env=False) as api:
        assert api.get(f"/vhosts/{name}").status_code == 404
