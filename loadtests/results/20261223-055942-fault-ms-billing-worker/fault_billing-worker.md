# Fault isolation: `billing-worker` stopped, ms

**PASSED**: nothing was lost, and every check ran.

- Started: 2026-12-23T05:59:42; 50 simulated staff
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
| stopping | 2.1 |
| down | 60.0 |
| starting | 1.6 |
| recovery | 120.0 |

`stopping` and `starting` are the changes themselves (`docker compose stop`; start until healthy). A request is in `healthy`, `down` or `recovery` only if its whole span fits there; one that overlaps the stop is under `stopping`, else one that overlaps the start under `starting`.

## Requests / failures per endpoint

| Endpoint | healthy | stopping | down | starting | recovery |
|---|---:|---:|---:|---:|---:|
| `GET /billing/accounts` | 189 / 0 | 2 / 0 | 215 / 0 | 4 / 0 | 379 / 0 |
| `GET /patients/{id}` | 498 / 0 | 21 / 0 | 520 / 0 | 15 / 0 | 1039 / 0 |
| `GET /patients/{id}/fhir` | 203 / 0 | 7 / 0 | 192 / 0 | 8 / 0 | 376 / 0 |
| `GET /patients?q=` | 637 / 0 | 18 / 0 | 637 / 0 | 23 / 0 | 1283 / 0 |
| `GET /wards` | 286 / 0 | 14 / 0 | 273 / 0 | 6 / 0 | 516 / 0 |
| `POST /admissions` | 121 / 0 | 5 / 0 | 137 / 0 | 2 / 0 | 263 / 0 |
| `POST /admissions/{id}/discharge` | 121 / 0 | 5 / 0 | 137 / 0 | 2 / 0 | 263 / 0 |
| `POST /appointments` | 215 / 0 | 3 / 0 | 188 / 0 | 4 / 0 | 385 / 0 |
| `POST /beds/{id}/status` | 121 / 0 | 5 / 0 | 137 / 0 | 2 / 0 | 263 / 0 |
| `POST /billing/accounts/{id}/payments` | 61 / 0 | 1 / 0 | 59 / 0 | 0 / 0 | 111 / 0 |
| `POST /patients` | 208 / 0 | 3 / 0 | 210 / 0 | 3 / 0 | 392 / 0 |

## Failures by status code

502 is the gateway finding no service; 503 is a service refusing; 504 is the gateway giving up waiting for one.

| Endpoint | healthy | stopping | down | starting | recovery |
|---|---|---|---|---|---|

## Backlog

Every event written before the service was back had its audit entry (and in the microservices had been billed) 18.9 s after it was back, under load (looked for once every 1 s).
After the load stopped, everything had drained within 0.1 s.
0 samples could not be read in full.

Unsent outbox rows (all services together) and messages ready in each queue, every 5 s and at the peak; the full series, one a second, is in `backlog.csv`.

| s | Phase | Unsent | audit.all | billing.admissions |
|---:|---|---:|---:|---:|
| 0 | healthy | 0 | 0 | 0 |
| 5 | healthy | 0 | 0 | 0 |
| 10 | healthy | 0 | 0 | 0 |
| 16 | healthy | 0 | 0 | 0 |
| 21 | healthy | 1 | 2 | 1 |
| 26 | healthy | 0 | 0 | 0 |
| 31 | healthy | 1 | 0 | 0 |
| 36 | healthy | 0 | 0 | 0 |
| 41 | healthy | 0 | 0 | 0 |
| 46 | healthy | 0 | 0 | 0 |
| 51 | healthy | 0 | 0 | 0 |
| 56 | healthy | 2 | 0 | 0 |
| 61 | stopping | 1 | 0 | 2 |
| 66 | down | 3 | 0 | 18 |
| 71 | down | 2 | 0 | 40 |
| 76 | down | 2 | 0 | 66 |
| 81 | down | 0 | 0 | 90 |
| 86 | down | 0 | 0 | 110 |
| 91 | down | 1 | 0 | 134 |
| 96 | down | 1 | 0 | 160 |
| 101 | down | 3 | 0 | 182 |
| 106 | down | 0 | 0 | 210 |
| 111 | down | 1 | 0 | 232 |
| 116 | down | 0 | 0 | 250 |
| 121 | down | 0 | 0 | 283 |
| 126 | recovery | 0 | 0 | 306 |
| 130 | recovery | 5 | 0 | 313 |
| 132 | recovery | 1 | 0 | 270 |
| 137 | recovery | 1 | 0 | 184 |
| 142 | recovery | 0 | 0 | 117 |
| 147 | recovery | 3 | 2 | 17 |
| 152 | recovery | 0 | 0 | 0 |
| 157 | recovery | 1 | 0 | 0 |
| 162 | recovery | 0 | 0 | 0 |
| 167 | recovery | 2 | 0 | 1 |
| 172 | recovery | 2 | 0 | 0 |
| 177 | recovery | 0 | 0 | 0 |
| 182 | recovery | 1 | 0 | 0 |
| 187 | recovery | 2 | 0 | 0 |
| 192 | recovery | 0 | 0 | 0 |
| 197 | recovery | 3 | 0 | 0 |
| 202 | recovery | 0 | 0 | 0 |
| 207 | recovery | 0 | 0 | 0 |
| 212 | recovery | 0 | 0 | 0 |
| 217 | recovery | 0 | 0 | 0 |
| 222 | recovery | 0 | 0 | 0 |
| 227 | recovery | 2 | 0 | 0 |
| 232 | recovery | 1 | 0 | 0 |
| 237 | recovery | 1 | 1 | 0 |
| 242 | recovery | 2 | 0 | 0 |
| 247 | recovery | 0 | 0 | 0 |

## End check

- Outbox events: 8065; without an audit entry: 0; audit entries of no outbox event: 0
- Discharged admissions: 528, of which 528 in this run (Locust saw 528 discharges succeed); without an invoice: 0; with more than one: 0
- Hash chain: valid, 8065 entries checked
- Dead-letter queues: `audit.all.dead` 0, `billing.admissions.dead` 0, `hms.unrouted` 0

## Not measured

- A crash or kill: the service was shut down cleanly, finishing what it was doing.
- Failure of PostgreSQL, Keycloak, RabbitMQ or the gateway.
- Audit and invoice lag during the fault, and container CPU and memory.
- Latency per phase (the times of every request are in `requests.csv`).
- Messages a consumer held unacknowledged are not in the queue depths.
- One run of one fault: no repetition, so no variation is known.
- M-sync has nothing that can be stopped by itself: it is one failure domain.
