"""The Directory between services: asks the Patients, Scheduling and
Admissions services over HTTP.

Each call carries the caller's own access token. A callee that is down, slow or answers
anything but a clear yes or no makes the request a 503: nothing is retried.

The calls run on their own threads and the request stops waiting at its deadline. httpx's
timeouts alone can't promise that: they apply to each phase separately, and none covers
the name lookup, which on a Docker network took 3.9 s to fail for a stopped service.
"""

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import httpx
from sqlalchemy.orm import Session

from hms.shared.directory import call_budget
from hms.shared.errors import ServiceUnavailableError

# A service on the same network accepts at once or is not there.
CONNECT_TIMEOUT_SECONDS = 0.5
# Below uvicorn's 5 s, so a pooled connection is dropped here before the callee closes it.
KEEPALIVE_SECONDS = 2.0

logger = logging.getLogger(__name__)


class HttpDirectory:
    """One pooled client for the whole process; `close` it on shutdown."""

    def __init__(
        self,
        patients_url: str,
        scheduling_url: str,
        admissions_url: str,
        timeout_seconds: float,
        token: Callable[[], str],
        *,
        max_connections: int = 40,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._patients_url = patients_url.rstrip("/")
        self._scheduling_url = scheduling_url.rstrip("/")
        self._admissions_url = admissions_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._token = token
        # Separate threads and room in the pool for each callee, so calls stuck on one
        # that is down can't hold up calls to the others.
        self._threads = {
            service: ThreadPoolExecutor(max_connections, thread_name_prefix=f"ask-{service}")
            for service in ("patients", "scheduling", "admissions")
        }
        self._client = httpx.Client(
            limits=httpx.Limits(
                max_connections=3 * max_connections,
                max_keepalive_connections=3 * max_connections,
                keepalive_expiry=KEEPALIVE_SECONDS,
            ),
            trust_env=False,  # never send the caller's token through a proxy
            transport=transport,
        )

    @property
    def is_closed(self) -> bool:
        return self._client.is_closed

    def close(self) -> None:
        # Calls already under way are abandoned, not stopped: Python waits for their threads
        # at exit, so the process can be slow to exit until they finish.
        for threads in self._threads.values():
            threads.shutdown(wait=False, cancel_futures=True)
        self._client.close()

    def patient_exists(self, session: Session, patient_id: str) -> bool:
        return self._exists("patients", self._patients_url, "patients", patient_id)

    def practitioner_exists(self, session: Session, practitioner_id: str) -> bool:
        return self._exists("scheduling", self._scheduling_url, "practitioners", practitioner_id)

    def patient_is_admitted(self, session: Session, patient_id: str) -> bool:
        return self._exists("admissions", self._admissions_url, "admitted-patients", patient_id)

    def _exists(self, service: str, base_url: str, collection: str, record_id: str) -> bool:
        # An ID that would change the path is no record's ID: they are UUIDs.
        if record_id in ("", ".", "..") or "/" in record_id:
            return False
        url = f"{base_url}/internal/{collection}/{quote(record_id, safe='')}/exists"
        unavailable = ServiceUnavailableError(f"The {service} service is unavailable. Try again.")

        remaining = self._remaining_seconds()
        if remaining <= 0:
            logger.warning("No time left to call the %s service", service)
            raise unavailable
        call = self._threads[service].submit(
            self._client.get,
            url,
            # Read here: the calling threads don't have the request's context.
            headers={"Authorization": f"Bearer {self._token()}"},
            timeout=httpx.Timeout(remaining, connect=min(CONNECT_TIMEOUT_SECONDS, remaining)),
        )
        try:
            response = call.result(timeout=remaining)
            if response.status_code != 200:
                logger.warning("The %s service answered %s", service, response.status_code)
                raise unavailable
            exists = response.json()["exists"]
            if not isinstance(exists, bool):
                raise TypeError("'exists' is not a boolean")
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            call.cancel()  # if it hasn't started, don't send it at all
            logger.warning("Call to the %s service failed: %s", service, type(exc).__name__)
            raise unavailable from exc
        return exists

    def _remaining_seconds(self) -> float:
        """What this call may take. The calls of one request share the time limit, so a
        request that makes two still answers in time."""
        budget = call_budget.get()
        if budget is None:
            return self._timeout_seconds
        if budget.deadline is None:
            budget.deadline = time.monotonic() + self._timeout_seconds
        return budget.deadline - time.monotonic()
