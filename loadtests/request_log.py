"""A second locustfile that only listens: the requests are those of locustfile.py alone.

    locust -f loadtests/locustfile.py,loadtests/request_log.py ...

Each of these is on when its environment variable names a file:

- LOADTEST_TRAFFIC_MARKER: created at the first request, holding its start (host clock);
  `<file>.stopped` once the users have been stopped.
- LOADTEST_REQUEST_LOG: one CSV line per request Locust counts, with its status code and
  whether Locust counts it as a failure.
- LOADTEST_STOP_FILE: when it appears, the run ends.
"""

import csv
import os
from pathlib import Path

import gevent
from locust import events

COLUMNS = ("start", "response_time_ms", "method", "name", "status", "failed")
MARKER = os.environ.get("LOADTEST_TRAFFIC_MARKER")
LOG = os.environ.get("LOADTEST_REQUEST_LOG")
STOP = os.environ.get("LOADTEST_STOP_FILE")

_state = {"marked": False, "file": None, "writer": None}


@events.request.add_listener
def record(request_type, name, response_time, exception=None, start_time=None, **extra):
    if MARKER and not _state["marked"]:
        _state["marked"] = True
        partial = Path(MARKER + ".partial")
        partial.write_text(repr(start_time), encoding="utf-8")
        partial.replace(MARKER)  # whoever sees the file sees its content too
    if LOG:
        if _state["writer"] is None:
            _state["file"] = open(LOG, "w", newline="", encoding="utf-8")  # noqa: SIM115
            _state["writer"] = csv.writer(_state["file"])
            _state["writer"].writerow(COLUMNS)
        response = extra.get("response")
        _state["writer"].writerow(
            (
                f"{start_time:.3f}",
                f"{response_time or 0:.1f}",
                request_type,
                name,
                getattr(response, "status_code", 0) or 0,  # 0: no response
                int(exception is not None),
            )
        )


@events.test_stop.add_listener
def stopped(**_: object) -> None:
    if _state["file"] is not None:
        _state["file"].flush()
    if MARKER:
        Path(MARKER + ".stopped").touch()


@events.quit.add_listener
def close(**_: object) -> None:
    # Also the requests that finished while the users were being stopped.
    if _state["file"] is not None:
        _state["file"].close()
        _state["file"] = _state["writer"] = None


@events.init.add_listener
def watch_for_the_stop_file(environment, **_: object) -> None:
    if not STOP:
        return

    def watch() -> None:
        while not Path(STOP).exists():
            gevent.sleep(0.5)
        environment.runner.quit()

    gevent.spawn(watch)
