"""A throwaway RabbitMQ vhost, so that the broker tests never touch the live stack's queues."""

from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx

MANAGEMENT_API = "http://127.0.0.1:15672/api"  # compose.yaml's local broker
LOGIN = ("hms", "hms_local_dev")


class VhostUnavailable(Exception):
    pass


@contextmanager
def private_vhost(url: str, api: str = MANAGEMENT_API) -> Iterator[str]:
    """Create a vhost on the broker, yield `url` pointed at it, and remove it afterwards.
    There is no fallback: if it cannot be created, `VhostUnavailable` is raised."""
    name = f"hms_test_{uuid4().hex[:12]}"
    parts = urlsplit(url)
    with httpx.Client(base_url=api, auth=LOGIN, timeout=30, trust_env=False) as client:

        def unavailable(error: httpx.HTTPError) -> VhostUnavailable:
            return VhostUnavailable(
                f"Cannot create a test vhost through the RabbitMQ management API at {api} "
                f"({type(error).__name__}: {error})"
            )

        try:
            client.put(f"/vhosts/{name}").raise_for_status()
        except httpx.HTTPError as error:
            raise unavailable(error) from error
        try:  # the vhost exists now, so it is deleted whatever happens next
            try:
                client.put(
                    f"/permissions/{name}/{parts.username}",
                    json={"configure": ".*", "write": ".*", "read": ".*"},
                ).raise_for_status()
            except httpx.HTTPError as error:
                raise unavailable(error) from error
            yield urlunsplit(parts._replace(path=f"/{name}"))
        finally:
            client.delete(f"/vhosts/{name}").raise_for_status()
