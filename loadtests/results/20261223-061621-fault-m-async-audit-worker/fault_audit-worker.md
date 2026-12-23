# Fault isolation: `audit-worker` stopped, m-async

**PASSED**: nothing was lost, and every check ran.

- Started: 2026-12-23T06:16:22; 50 simulated staff
- Version: `m-async`
- Commit `b33b96d`; the working tree was clean
- Image: `sha256:42c98c4cf0f1efabd84dd15949d0197739e33dfb26312d29fcd3fcbb5f0bc741`

| Container | CPUs | Memory MB |
|---|---:|---:|
| `audit-worker` | 0.3 | 256 |
| `db` | 1 | 1024 |
| `gateway` | 0.2 | 64 |
| `keycloak` | 1 | 1024 |
| `monolith-async` | 2.2 | 1344 |
| `rabbitmq` | 0.3 | 384 |

## Phases

| Phase | Seconds |
|---|---:|
| healthy | 60.0 |
| stopping | 1.4 |
| down | 60.0 |
| starting | 1.2 |
| recovery | 120.0 |

`stopping` and `starting` are the changes themselves (`docker compose stop`; start until healthy). A request is in `healthy`, `down` or `recovery` only if its whole span fits there; one that overlaps the stop is under `stopping`, else one that overlaps the start under `starting`.

## Requests / failures per endpoint

| Endpoint | healthy | stopping | down | starting | recovery |
|---|---:|---:|---:|---:|---:|
| `GET /billing/accounts` | 212 / 0 | 9 / 0 | 210 / 0 | 5 / 0 | 350 / 0 |
| `GET /patients/{id}` | 527 / 0 | 12 / 0 | 511 / 0 | 15 / 0 | 1065 / 0 |
| `GET /patients/{id}/fhir` | 186 / 0 | 4 / 0 | 186 / 0 | 3 / 0 | 384 / 0 |
| `GET /patients?q=` | 653 / 0 | 20 / 0 | 636 / 0 | 17 / 0 | 1303 / 0 |
| `GET /wards` | 254 / 0 | 6 / 0 | 257 / 0 | 3 / 0 | 543 / 0 |
| `POST /admissions` | 121 / 0 | 1 / 0 | 146 / 0 | 1 / 0 | 277 / 0 |
| `POST /admissions/{id}/discharge` | 121 / 0 | 1 / 0 | 146 / 0 | 1 / 0 | 277 / 0 |
| `POST /appointments` | 202 / 0 | 5 / 0 | 192 / 0 | 6 / 0 | 382 / 0 |
| `POST /beds/{id}/status` | 121 / 0 | 1 / 0 | 146 / 0 | 1 / 0 | 277 / 0 |
| `POST /billing/accounts/{id}/payments` | 60 / 0 | 4 / 0 | 69 / 0 | 2 / 0 | 109 / 0 |
| `POST /patients` | 199 / 0 | 8 / 0 | 223 / 0 | 4 / 0 | 402 / 0 |

## Failures by status code

502 is the gateway finding no service; 503 is a service refusing; 504 is the gateway giving up waiting for one.

| Endpoint | healthy | stopping | down | starting | recovery |
|---|---|---|---|---|---|

## Backlog

Every event written before the service was back had its audit entry (and in the microservices had been billed) 29.0 s after it was back, under load (looked for once every 1 s).
After the load stopped, everything had drained within 0.1 s.
0 samples could not be read in full.

Unsent outbox rows (all services together) and messages ready in each queue, every 5 s and at the peak; the full series, one a second, is in `backlog.csv`.

| s | Phase | Unsent | audit.all | billing.admissions |
|---:|---|---:|---:|---:|
| 0 | healthy | 0 | 0 | 0 |
| 5 | healthy | 2 | 0 | 0 |
| 10 | healthy | 0 | 0 | 0 |
| 16 | healthy | 0 | 0 | 0 |
| 21 | healthy | 0 | 0 | 0 |
| 26 | healthy | 1 | 0 | 0 |
| 31 | healthy | 0 | 0 | 0 |
| 36 | healthy | 2 | 0 | 0 |
| 41 | healthy | 0 | 0 | 0 |
| 46 | healthy | 1 | 0 | 0 |
| 51 | healthy | 0 | 0 | 0 |
| 56 | healthy | 1 | 0 | 0 |
| 61 | stopping | 3 | 17 | 0 |
| 66 | down | 6 | 171 | 0 |
| 71 | down | 0 | 332 | 0 |
| 76 | down | 0 | 486 | 0 |
| 81 | down | 1 | 618 | 0 |
| 86 | down | 0 | 779 | 0 |
| 91 | down | 2 | 947 | 0 |
| 96 | down | 0 | 1109 | 0 |
| 101 | down | 0 | 1246 | 0 |
| 106 | down | 0 | 1398 | 0 |
| 111 | down | 6 | 1583 | 0 |
| 116 | down | 1 | 1708 | 0 |
| 121 | down | 0 | 1862 | 0 |
| 125 | recovery | 0 | 1988 | 0 |
| 126 | recovery | 0 | 1951 | 0 |
| 131 | recovery | 3 | 1691 | 0 |
| 136 | recovery | 0 | 1449 | 0 |
| 141 | recovery | 0 | 1227 | 0 |
| 147 | recovery | 0 | 1027 | 0 |
| 152 | recovery | 7 | 787 | 0 |
| 157 | recovery | 1 | 582 | 0 |
| 162 | recovery | 0 | 345 | 0 |
| 167 | recovery | 0 | 103 | 0 |
| 172 | recovery | 1 | 0 | 0 |
| 177 | recovery | 0 | 0 | 0 |
| 182 | recovery | 0 | 0 | 0 |
| 187 | recovery | 1 | 0 | 0 |
| 192 | recovery | 3 | 2 | 0 |
| 197 | recovery | 0 | 0 | 0 |
| 202 | recovery | 1 | 0 | 0 |
| 207 | recovery | 0 | 0 | 0 |
| 212 | recovery | 1 | 0 | 0 |
| 217 | recovery | 0 | 0 | 0 |
| 222 | recovery | 0 | 0 | 0 |
| 227 | recovery | 1 | 0 | 0 |
| 232 | recovery | 0 | 0 | 0 |
| 237 | recovery | 2 | 0 | 0 |
| 242 | recovery | 0 | 0 | 0 |

## End check

- Outbox events: 8188; without an audit entry: 0; audit entries of no outbox event: 0
- Discharged admissions: 546, of which 546 in this run (Locust saw 546 discharges succeed); without an invoice: 0; with more than one: 0
- Hash chain: valid, 8188 entries checked
- Dead-letter queues: `audit.all.dead` 0, `billing.admissions.dead` 0, `hms.unrouted` 0

## Not measured

- A crash or kill: the service was shut down cleanly, finishing what it was doing.
- Failure of PostgreSQL, Keycloak, RabbitMQ or the gateway.
- Audit and invoice lag during the fault, and container CPU and memory.
- Latency per phase (the times of every request are in `requests.csv`).
- Messages a consumer held unacknowledged are not in the queue depths.
- One run of one fault: no repetition, so no variation is known.
- M-sync has nothing that can be stopped by itself: it is one failure domain.
