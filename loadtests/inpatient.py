"""The load test's inpatient stay, and what becomes of its bed and patient when it fails.

On the healthy path: admit, discharge, clean the bed, and both go back to their pools. When
the system fails, neither pool may run dry (or later failures would never be seen), and a
patient who may still be admitted must not be admitted again:

- admission refused by the service (503): nothing was saved, so both go back;
- admission answered by the gateway with 502: both go back, but the service may have saved
  it before the connection broke, so the patient is checked before being admitted again;
- admission answered by nothing (0) or by the gateway giving up (504): it may have been
  saved, so ask. Saved: carry the stay on. Otherwise both go back, and the patient is checked
  before being admitted again: "not found" does not rule out a commit still to come;
- a checked patient who turns out to be admitted: that stay is ended instead, with its own
  bed, and the bed just taken goes back;
- discharge failed: the patient is still admitted, so the stay's bed and the patient are held,
  and a later task finishes the stay;
- anything else refused: the bed is not used again.

Takes Locust's client, but imports nothing of Locust.
"""

from collections import deque
from collections.abc import Callable
from typing import Any

REFUSED = 503  # the service's own refusal
BAD_GATEWAY = 502
LOST = (0, 504)  # no response: the request may have been carried out


def inpatient_stay(
    client: Any,
    header: Callable[[str], dict[str, str]],
    beds: deque[str],
    patients: deque[str],
    held: deque[tuple[str, str, str]],
    doubtful: set[str],
) -> None:
    """Admit, discharge (billing issues the invoice), then clean the bed."""
    if held:
        _finish_held(client, header, beds, patients, held)
    if not beds or not patients:
        return  # every load-test bed is busy; a real ward would queue too
    bed_id, patient_id = beds.popleft(), patients.popleft()

    def give_back() -> None:
        patients.append(patient_id)
        _return_bed(beds, bed_id)

    if patient_id in doubtful:
        stays = _admitted(client, header, patient_id)
        if stays is None:
            give_back()
            return
        doubtful.discard(patient_id)
        if stays:  # the admission that got no answer was saved: end it instead
            stay_id, stay_bed = stays[0]["id"], stays[0]["current_bed_id"]
            _return_bed(beds, bed_id)  # never used
            if not _discharge(client, header, stay_id):
                held.append((stay_bed, stay_id, patient_id))
                return
            patients.append(patient_id)
            if _clean(client, header, stay_bed):
                _return_bed(beds, stay_bed)
            return

    admitted = client.post(
        "/admissions",
        json={"patient_id": patient_id, "bed_id": bed_id, "reason": "Load test stay"},
        headers=header("doctor"),
        name="POST /admissions",
    )
    if admitted.ok:
        stay_id = admitted.json()["id"]
    elif admitted.status_code in (REFUSED, BAD_GATEWAY):
        if admitted.status_code == BAD_GATEWAY:
            doubtful.add(patient_id)
        give_back()
        return
    elif admitted.status_code in LOST:
        stays = _admitted(client, header, patient_id)
        if not stays:
            doubtful.add(patient_id)
            give_back()
            return
        stay_id = stays[0]["id"]
    else:
        patients.append(patient_id)
        return

    if not _discharge(client, header, stay_id):
        held.append((bed_id, stay_id, patient_id))
        return
    released = _clean(client, header, bed_id)
    patients.append(patient_id)
    if released:
        _return_bed(beds, bed_id)


def _finish_held(client, header, beds, patients, held) -> None:
    bed_id, stay_id, patient_id = held.popleft()
    stays = _admitted(client, header, patient_id)
    # No admitted stay: the discharge was saved after all, so only the bed is left to clean.
    if stays is None or (stays and not _discharge(client, header, stay_id)):
        held.append((bed_id, stay_id, patient_id))
        return
    patients.append(patient_id)
    if _clean(client, header, bed_id):
        _return_bed(beds, bed_id)


def _return_bed(beds: deque[str], bed_id: str) -> None:
    if bed_id not in beds:  # one bed, one place in the pool
        beds.append(bed_id)


def _admitted(client, header, patient_id: str) -> list[dict] | None:
    """The patient's current stays; None if the system can't say."""
    found = client.get(
        "/admissions",
        params={"patient_id": patient_id, "status": "admitted"},
        headers=header("doctor"),
        name="GET /admissions",
    )
    return found.json() if found.ok else None


def _discharge(client, header, stay_id: str) -> bool:
    return client.post(
        f"/admissions/{stay_id}/discharge",
        json={"disposition": "home"},
        headers=header("doctor"),
        name="POST /admissions/{id}/discharge",
    ).ok


def _clean(client, header, bed_id: str) -> bool:
    return client.post(
        f"/beds/{bed_id}/status",
        json={"status": "available"},
        headers=header("nurse"),
        name="POST /beds/{id}/status",
    ).ok
