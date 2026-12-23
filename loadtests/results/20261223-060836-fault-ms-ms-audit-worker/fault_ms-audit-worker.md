# Fault isolation: `ms-audit-worker` stopped, ms

**PASSED**: nothing was lost, and every check ran.

- Started: 2026-12-23T06:08:36; 50 simulated staff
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
| stopping | 1.2 |
| down | 60.0 |
| starting | 1.4 |
| recovery | 120.0 |

`stopping` and `starting` are the changes themselves (`docker compose stop`; start until healthy). A request is in `healthy`, `down` or `recovery` only if its whole span fits there; one that overlaps the stop is under `stopping`, else one that overlaps the start under `starting`.

## Requests / failures per endpoint

| Endpoint | healthy | stopping | down | starting | recovery |
|---|---:|---:|---:|---:|---:|
| `GET /billing/accounts` | 170 / 0 | 7 / 0 | 194 / 0 | 4 / 0 | 407 / 0 |
| `GET /patients/{id}` | 564 / 0 | 17 / 0 | 522 / 0 | 13 / 0 | 1038 / 0 |
| `GET /patients/{id}/fhir` | 212 / 0 | 2 / 0 | 178 / 0 | 2 / 0 | 406 / 0 |
| `GET /patients?q=` | 659 / 0 | 12 / 0 | 671 / 0 | 14 / 0 | 1301 / 0 |
| `GET /wards` | 262 / 0 | 2 / 0 | 252 / 0 | 3 / 0 | 515 / 0 |
| `POST /admissions` | 129 / 0 | 0 / 0 | 128 / 0 | 5 / 0 | 266 / 0 |
| `POST /admissions/{id}/discharge` | 129 / 0 | 0 / 0 | 128 / 0 | 5 / 0 | 266 / 0 |
| `POST /appointments` | 214 / 0 | 5 / 0 | 216 / 0 | 5 / 0 | 392 / 0 |
| `POST /beds/{id}/status` | 129 / 0 | 0 / 0 | 128 / 0 | 5 / 0 | 266 / 0 |
| `POST /billing/accounts/{id}/payments` | 51 / 0 | 2 / 0 | 65 / 0 | 1 / 0 | 145 / 0 |
| `POST /patients` | 177 / 0 | 3 / 0 | 198 / 0 | 7 / 0 | 401 / 0 |

## Failures by status code

502 is the gateway finding no service; 503 is a service refusing; 504 is the gateway giving up waiting for one.

| Endpoint | healthy | stopping | down | starting | recovery |
|---|---|---|---|---|---|

## Backlog

Every event written before the service was back had its audit entry (and in the microservices had been billed) 29.3 s after it was back, under load (looked for once every 1 s).
After the load stopped, everything had drained within 0.1 s.
0 samples could not be read in full.

Unsent outbox rows (all services together) and messages ready in each queue, every 5 s and at the peak; the full series, one a second, is in `backlog.csv`.

| s | Phase | Unsent | audit.all | billing.admissions |
|---:|---|---:|---:|---:|
| 0 | healthy | 0 | 0 | 0 |
| 6 | healthy | 3 | 2 | 1 |
| 11 | healthy | 0 | 0 | 0 |
| 16 | healthy | 0 | 0 | 0 |
| 21 | healthy | 0 | 0 | 0 |
| 26 | healthy | 0 | 0 | 0 |
| 31 | healthy | 0 | 0 | 0 |
| 36 | healthy | 2 | 0 | 0 |
| 41 | healthy | 2 | 0 | 0 |
| 46 | healthy | 1 | 0 | 0 |
| 51 | healthy | 0 | 0 | 0 |
| 56 | healthy | 0 | 0 | 0 |
| 61 | stopping | 0 | 19 | 0 |
| 66 | down | 1 | 164 | 0 |
| 71 | down | 2 | 324 | 0 |
| 76 | down | 1 | 474 | 0 |
| 81 | down | 1 | 618 | 0 |
| 86 | down | 0 | 752 | 0 |
| 91 | down | 1 | 882 | 0 |
| 96 | down | 1 | 1029 | 0 |
| 101 | down | 1 | 1174 | 0 |
| 106 | down | 6 | 1333 | 0 |
| 111 | down | 1 | 1484 | 0 |
| 117 | down | 2 | 1634 | 0 |
| 122 | starting | 2 | 1784 | 0 |
| 126 | recovery | 1 | 1922 | 0 |
| 127 | recovery | 1 | 1880 | 0 |
| 132 | recovery | 0 | 1680 | 0 |
| 137 | recovery | 0 | 1453 | 0 |
| 142 | recovery | 1 | 1278 | 0 |
| 147 | recovery | 0 | 1073 | 0 |
| 152 | recovery | 2 | 860 | 0 |
| 157 | recovery | 1 | 630 | 0 |
| 162 | recovery | 1 | 413 | 0 |
| 167 | recovery | 2 | 206 | 0 |
| 172 | recovery | 2 | 0 | 0 |
| 177 | recovery | 0 | 0 | 0 |
| 182 | recovery | 1 | 0 | 0 |
| 187 | recovery | 1 | 0 | 0 |
| 192 | recovery | 3 | 0 | 0 |
| 197 | recovery | 2 | 0 | 0 |
| 202 | recovery | 2 | 0 | 0 |
| 207 | recovery | 0 | 0 | 0 |
| 212 | recovery | 0 | 0 | 0 |
| 218 | recovery | 0 | 0 | 0 |
| 223 | recovery | 0 | 0 | 0 |
| 228 | recovery | 0 | 0 | 0 |
| 233 | recovery | 1 | 0 | 0 |
| 238 | recovery | 4 | 2 | 0 |
| 243 | recovery | 1 | 0 | 0 |

## End check

- Outbox events: 8212; without an audit entry: 0; audit entries of no outbox event: 0
- Discharged admissions: 528, of which 528 in this run (Locust saw 528 discharges succeed); without an invoice: 0; with more than one: 0
- Hash chain: valid, 8212 entries checked
- Dead-letter queues: `audit.all.dead` 0, `billing.admissions.dead` 0, `hms.unrouted` 0

## Not measured

- A crash or kill: the service was shut down cleanly, finishing what it was doing.
- Failure of PostgreSQL, Keycloak, RabbitMQ or the gateway.
- Audit and invoice lag during the fault, and container CPU and memory.
- Latency per phase (the times of every request are in `requests.csv`).
- Messages a consumer held unacknowledged are not in the queue depths.
- One run of one fault: no repetition, so no variation is known.
- M-sync has nothing that can be stopped by itself: it is one failure domain.
