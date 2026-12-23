# Load test: m-async, speed run 2 of 3

- Started: 2026-12-23T02:45:00  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine
- Version: `m-async`
- Commit `23c462e`; the working tree was clean
- Image: `sha256:42c98c4cf0f1efabd84dd15949d0197739e33dfb26312d29fcd3fcbb5f0bc741`

| Container | CPUs | Memory MB |
|---|---:|---:|
| `audit-worker` | 0.3 | 256 |
| `db` | 1 | 1024 |
| `gateway` | 0.2 | 64 |
| `keycloak` | 1 | 1024 |
| `monolith-async` | 2.2 | 1344 |
| `rabbitmq` | 0.3 | 384 |

| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 501 | 0 | 8.5 | 16 | 35 | 290 | 16% / 51% |
| 25 | 1308 | 0 | 22.0 | 13 | 35 | 68 | 21% / 50% |
| 50 | 2550 | 0 | 42.9 | 12 | 37 | 220 | 26% / 63% |
| 100 | 4974 | 0 | 83.5 | 17 | 88 | 750 | 41% / 65% |
| 200 | 6438 | 0 | 107.8 | 530 | 1500 | 2100 | 57% / 71% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-audit-worker-1` | 3% | 7% | 71 |
| 10 | `hms-db-1` | 7% | 15% | 96 |
| 10 | `hms-gateway-1` | 1% | 3% | 12 |
| 10 | `hms-keycloak-1` | 2% | 15% | 414 |
| 10 | `hms-monolith-async-1` | 19% | 34% | 395 |
| 10 | `hms-rabbitmq-1` | 3% | 8% | 119 |
| 25 | `hms-audit-worker-1` | 7% | 17% | 71 |
| 25 | `hms-db-1` | 10% | 19% | 115 |
| 25 | `hms-gateway-1` | 2% | 3% | 12 |
| 25 | `hms-keycloak-1` | 2% | 17% | 414 |
| 25 | `hms-monolith-async-1` | 33% | 62% | 398 |
| 25 | `hms-rabbitmq-1` | 5% | 11% | 131 |
| 50 | `hms-audit-worker-1` | 12% | 19% | 71 |
| 50 | `hms-db-1` | 15% | 24% | 133 |
| 50 | `hms-gateway-1` | 3% | 4% | 13 |
| 50 | `hms-keycloak-1` | 2% | 21% | 414 |
| 50 | `hms-monolith-async-1` | 50% | 68% | 403 |
| 50 | `hms-rabbitmq-1` | 6% | 13% | 125 |
| 100 | `hms-audit-worker-1` | 26% | 31% | 71 |
| 100 | `hms-db-1` | 31% | 107% | 180 |
| 100 | `hms-gateway-1` | 6% | 7% | 14 |
| 100 | `hms-keycloak-1` | 3% | 28% | 415 |
| 100 | `hms-monolith-async-1` | 104% | 175% | 412 |
| 100 | `hms-rabbitmq-1` | 10% | 18% | 126 |
| 200 | `hms-audit-worker-1` | 9% | 29% | 71 |
| 200 | `hms-db-1` | 94% | 107% | 227 |
| 200 | `hms-gateway-1` | 6% | 8% | 18 |
| 200 | `hms-keycloak-1` | 3% | 14% | 426 |
| 200 | `hms-monolith-async-1` | 200% | 231% | 450 |
| 200 | `hms-rabbitmq-1` | 10% | 18% | 132 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions/{id}/discharge` | 284 | 0 | 1600 | 2400 |
| `POST /admissions` | 290 | 0 | 1400 | 2100 |
| `POST /billing/accounts/{id}/payments` | 161 | 0 | 990 | 1600 |
| `POST /appointments` | 456 | 0 | 740 | 1400 |
| `GET /billing/accounts` | 468 | 0 | 650 | 1200 |
| `GET /patients/{id}` | 1277 | 0 | 480 | 1100 |
| `GET /patients/{id}/fhir` | 476 | 0 | 480 | 1100 |
| `POST /beds/{id}/status` | 279 | 0 | 520 | 1100 |
| `POST /patients` | 471 | 0 | 550 | 1100 |
| `GET /wards` | 673 | 0 | 420 | 960 |
| `GET /patients?q=` | 1603 | 0 | 400 | 950 |
