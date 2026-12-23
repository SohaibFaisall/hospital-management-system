# Fault isolation: `patients` stopped, ms

**PASSED**: nothing was lost, and every check ran.

- Started: 2026-12-23T05:50:27; 50 simulated staff
- Version: `ms`
- Commit `b33b96d`; the working tree was clean
- Image: `sha256:42c98c4cf0f1efabd84dd15949d0197739e33dfb26312d29fcd3fcbb5f0bc741`

| Container | CPUs | Memory MB |
|---|---:|---:|
| `admissions` | 0.6 | 224 |
| `audit` | 0.2 | 192 |
| `billing` | 0.3 | 192 |
| `billing-worker` | 0.2 | 128 |
| `db` | 1 | 1024 |
| `keycloak` | 1 | 1024 |
| `ms-audit-worker` | 0.3 | 128 |
| `ms-gateway` | 0.1 | 64 |
| `patients` | 0.7 | 480 |
| `rabbitmq` | 0.3 | 384 |
| `scheduling` | 0.3 | 256 |

## Phases

| Phase | Seconds |
|---|---:|
| healthy | 60.0 |
| stopping | 1.3 |
| down | 60.0 |
| starting | 4.6 |
| recovery | 120.0 |

`stopping` and `starting` are the changes themselves (`docker compose stop`; start until healthy). A request is in `healthy`, `down` or `recovery` only if its whole span fits there; one that overlaps the stop is under `stopping`, else one that overlaps the start under `starting`.

## Requests / failures per endpoint

| Endpoint | healthy | stopping | down | starting | recovery |
|---|---:|---:|---:|---:|---:|
| `GET /billing/accounts` | 193 / 0 | 5 / 0 | 81 / 0 | 11 / 0 | 432 / 0 |
| `GET /patients/{id}` | 507 / 0 | 11 / 9 | 188 / 188 | 23 / 13 | 988 / 0 |
| `GET /patients/{id}/fhir` | 208 / 0 | 5 / 4 | 80 / 80 | 16 / 8 | 399 / 0 |
| `GET /patients?q=` | 634 / 0 | 13 / 9 | 222 / 222 | 36 / 25 | 1297 / 0 |
| `GET /wards` | 286 / 0 | 7 / 0 | 100 / 0 | 10 / 0 | 510 / 0 |
| `POST /admissions` | 130 / 0 | 4 / 2 | 49 / 49 | 5 / 2 | 255 / 0 |
| `POST /admissions/{id}/discharge` | 130 / 0 | 2 / 0 | 0 / 0 | 3 / 0 | 255 / 0 |
| `POST /appointments` | 197 / 0 | 4 / 3 | 78 / 78 | 7 / 2 | 434 / 0 |
| `POST /beds/{id}/status` | 130 / 0 | 2 / 0 | 0 / 0 | 3 / 0 | 255 / 0 |
| `POST /billing/accounts/{id}/payments` | 61 / 0 | 2 / 0 | 33 / 0 | 3 / 0 | 136 / 0 |
| `POST /patients` | 189 / 0 | 4 / 4 | 60 / 60 | 10 / 6 | 349 / 0 |

## Failures by status code

502 is the gateway finding no service; 503 is a service refusing; 504 is the gateway giving up waiting for one.

| Endpoint | healthy | stopping | down | starting | recovery |
|---|---|---|---|---|---|
| `GET /patients/{id}` | — | 502: 7, 504: 2 | 502: 175, 504: 13 | 502: 13 | — |
| `GET /patients/{id}/fhir` | — | 502: 4 | 502: 72, 504: 8 | 502: 8 | — |
| `GET /patients?q=` | — | 502: 8, 504: 1 | 502: 206, 504: 16 | 502: 25 | — |
| `POST /admissions` | — | 503: 2 | 503: 49 | 503: 2 | — |
| `POST /appointments` | — | 503: 3 | 503: 78 | 503: 2 | — |
| `POST /patients` | — | 502: 3, 504: 1 | 502: 57, 504: 3 | 502: 6 | — |

## Backlog

Every event written before the service was back had its audit entry (and in the microservices had been billed) 0.6 s after it was back, under load (looked for once every 1 s).
After the load stopped, everything had drained within 0.1 s.
0 samples could not be read in full.

Unsent outbox rows (all services together) and messages ready in each queue, every 5 s and at the peak; the full series, one a second, is in `backlog.csv`.

| s | Phase | Unsent | audit.all | billing.admissions |
|---:|---|---:|---:|---:|
| 0 | healthy | 0 | 0 | 0 |
| 5 | healthy | 4 | 2 | 0 |
| 11 | healthy | 1 | 0 | 0 |
| 16 | healthy | 3 | 0 | 0 |
| 21 | healthy | 6 | 1 | 0 |
| 26 | healthy | 0 | 0 | 0 |
| 31 | healthy | 0 | 0 | 0 |
| 36 | healthy | 0 | 0 | 0 |
| 41 | healthy | 1 | 0 | 0 |
| 46 | healthy | 1 | 0 | 0 |
| 51 | healthy | 0 | 0 | 0 |
| 56 | healthy | 2 | 0 | 0 |
| 61 | stopping | 0 | 0 | 0 |
| 66 | down | 0 | 0 | 0 |
| 71 | down | 0 | 0 | 0 |
| 76 | down | 0 | 0 | 0 |
| 81 | down | 0 | 0 | 0 |
| 86 | down | 0 | 0 | 0 |
| 91 | down | 0 | 0 | 0 |
| 96 | down | 0 | 0 | 0 |
| 101 | down | 0 | 0 | 0 |
| 106 | down | 0 | 0 | 0 |
| 111 | down | 0 | 0 | 0 |
| 116 | down | 0 | 0 | 0 |
| 121 | starting | 0 | 0 | 0 |
| 126 | recovery | 2 | 0 | 0 |
| 131 | recovery | 3 | 0 | 0 |
| 136 | recovery | 0 | 0 | 0 |
| 142 | recovery | 0 | 0 | 0 |
| 147 | recovery | 0 | 0 | 0 |
| 152 | recovery | 1 | 0 | 0 |
| 157 | recovery | 1 | 0 | 0 |
| 162 | recovery | 5 | 0 | 0 |
| 167 | recovery | 1 | 0 | 0 |
| 172 | recovery | 0 | 0 | 0 |
| 177 | recovery | 1 | 0 | 0 |
| 182 | recovery | 4 | 2 | 0 |
| 187 | recovery | 1 | 0 | 0 |
| 192 | recovery | 0 | 0 | 0 |
| 197 | recovery | 1 | 0 | 0 |
| 202 | recovery | 2 | 0 | 0 |
| 203 | recovery | 6 | 4 | 2 |
| 207 | recovery | 0 | 0 | 0 |
| 212 | recovery | 0 | 0 | 0 |
| 217 | recovery | 1 | 0 | 0 |
| 222 | recovery | 5 | 0 | 0 |
| 227 | recovery | 2 | 0 | 0 |
| 232 | recovery | 1 | 0 | 0 |
| 237 | recovery | 3 | 0 | 0 |
| 242 | recovery | 2 | 0 | 0 |
| 247 | recovery | 0 | 0 | 0 |

## End check

- Outbox events: 6329; without an audit entry: 0; audit entries of no outbox event: 0
- Discharged admissions: 390, of which 390 in this run (Locust saw 390 discharges succeed); without an invoice: 0; with more than one: 0
- Hash chain: valid, 6329 entries checked
- Dead-letter queues: `audit.all.dead` 0, `billing.admissions.dead` 0, `hms.unrouted` 0

## Not measured

- A crash or kill: the service was shut down cleanly, finishing what it was doing.
- Failure of PostgreSQL, Keycloak, RabbitMQ or the gateway.
- Audit and invoice lag during the fault, and container CPU and memory.
- Latency per phase (the times of every request are in `requests.csv`).
- Messages a consumer held unacknowledged are not in the queue depths.
- One run of one fault: no repetition, so no variation is known.
- M-sync has nothing that can be stopped by itself: it is one failure domain.
