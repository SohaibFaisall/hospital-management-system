# Load test: m-async, speed run 3 of 3

- Started: 2026-12-23T03:45:12  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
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
| 10 | 512 | 0 | 8.7 | 17 | 38 | 290 | 16% / 28% |
| 25 | 1270 | 0 | 21.4 | 12 | 31 | 330 | 22% / 52% |
| 50 | 2509 | 0 | 42.2 | 12 | 47 | 250 | 32% / 98% |
| 100 | 4955 | 0 | 83.2 | 16 | 73 | 380 | 40% / 59% |
| 200 | 6094 | 0 | 102.0 | 640 | 1800 | 2500 | 57% / 76% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-audit-worker-1` | 3% | 5% | 69 |
| 10 | `hms-db-1` | 7% | 14% | 89 |
| 10 | `hms-gateway-1` | 1% | 3% | 10 |
| 10 | `hms-keycloak-1` | 2% | 18% | 409 |
| 10 | `hms-monolith-async-1` | 19% | 31% | 352 |
| 10 | `hms-rabbitmq-1` | 3% | 8% | 118 |
| 25 | `hms-audit-worker-1` | 6% | 12% | 70 |
| 25 | `hms-db-1` | 10% | 17% | 102 |
| 25 | `hms-gateway-1` | 2% | 4% | 10 |
| 25 | `hms-keycloak-1` | 2% | 14% | 410 |
| 25 | `hms-monolith-async-1` | 30% | 48% | 353 |
| 25 | `hms-rabbitmq-1` | 4% | 9% | 117 |
| 50 | `hms-audit-worker-1` | 12% | 21% | 70 |
| 50 | `hms-db-1` | 15% | 31% | 125 |
| 50 | `hms-gateway-1` | 3% | 4% | 11 |
| 50 | `hms-keycloak-1` | 3% | 31% | 420 |
| 50 | `hms-monolith-async-1` | 50% | 83% | 358 |
| 50 | `hms-rabbitmq-1` | 6% | 16% | 110 |
| 100 | `hms-audit-worker-1` | 25% | 32% | 70 |
| 100 | `hms-db-1` | 30% | 83% | 145 |
| 100 | `hms-gateway-1` | 6% | 7% | 12 |
| 100 | `hms-keycloak-1` | 3% | 16% | 416 |
| 100 | `hms-monolith-async-1` | 106% | 173% | 366 |
| 100 | `hms-rabbitmq-1` | 11% | 21% | 117 |
| 200 | `hms-audit-worker-1` | 15% | 32% | 70 |
| 200 | `hms-db-1` | 93% | 106% | 215 |
| 200 | `hms-gateway-1` | 6% | 8% | 16 |
| 200 | `hms-keycloak-1` | 2% | 13% | 416 |
| 200 | `hms-monolith-async-1` | 202% | 230% | 412 |
| 200 | `hms-rabbitmq-1` | 11% | 19% | 116 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions/{id}/discharge` | 300 | 0 | 1900 | 2900 |
| `POST /admissions` | 309 | 0 | 1600 | 2600 |
| `POST /billing/accounts/{id}/payments` | 142 | 0 | 970 | 1700 |
| `GET /billing/accounts` | 418 | 0 | 770 | 1600 |
| `POST /appointments` | 435 | 0 | 820 | 1500 |
| `GET /patients/{id}/fhir` | 440 | 0 | 570 | 1400 |
| `POST /beds/{id}/status` | 298 | 0 | 690 | 1400 |
| `GET /patients/{id}` | 1140 | 0 | 580 | 1300 |
| `GET /wards` | 623 | 0 | 540 | 1300 |
| `POST /patients` | 458 | 0 | 610 | 1300 |
| `GET /patients?q=` | 1531 | 0 | 490 | 1200 |
