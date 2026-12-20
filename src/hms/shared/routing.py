"""Routes that commit before FastAPI builds the response (ADR-0011)."""

import functools
import inspect
from collections.abc import Callable
from typing import Any

from fastapi.routing import APIRoute

from hms.shared.db import request_session


class TransactionalRoute(APIRoute):
    """Commits the request's transaction in the endpoint's own thread, as soon as it returns.

    FastAPI otherwise commits a request-scoped session only after serialising the
    response, and for synchronous endpoints that step needs a free thread from a shared
    pool. A request holding the audit chain lock could then wait for a thread while
    every thread waited for that lock: a deadlock the first load test found at
    100 simulated staff. Committing here releases the lock before any further wait.
    """

    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        super().__init__(path, _commit_when_done(endpoint), **kwargs)


def _commit_when_done(endpoint: Callable[..., Any]) -> Callable[..., Any]:
    if inspect.iscoroutinefunction(endpoint):
        return endpoint  # async endpoints don't use the thread pool for serialisation

    @functools.wraps(endpoint)  # keeps the signature FastAPI reads parameters from
    def run_then_commit(*args: Any, **kwargs: Any) -> Any:
        result = endpoint(*args, **kwargs)
        session = request_session.get()
        if session is not None:
            session.commit()
        return result

    return run_then_commit
