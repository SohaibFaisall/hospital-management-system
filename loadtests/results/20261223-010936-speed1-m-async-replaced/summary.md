# Load test: m-async, speed run 1 of 3

- Started: 2026-12-23T01:09:36  ·  commit `14b1fd2`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine
- Version: `m-async`
- Commit `14b1fd2`; the working tree was clean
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
| 10 | 527 | 0 | 8.9 | 15 | 37 | 52 | 21% / 77% |
| 25 | 1231 | 0 | 20.8 | 28 | 140 | 400 | 51% / 99% |
| 50 | 2327 | 0 | 39.1 | 43 | 220 | 760 | 60% / 98% |
| 100 | 3512 | 0 | 59.3 | 330 | 1200 | 2300 | 64% / 82% |
| 200 | 3610 | 0 | 59.9 | 1800 | 3600 | 4700 | 67% / 89% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-audit-worker-1` | 3% | 11% | 70 |
| 10 | `hms-db-1` | 7% | 18% | 89 |
| 10 | `hms-gateway-1` | 1% | 2% | 12 |
| 10 | `hms-keycloak-1` | 2% | 18% | 408 |
| 10 | `hms-monolith-async-1` | 19% | 38% | 388 |
| 10 | `hms-rabbitmq-1` | 3% | 9% | 141 |
| 25 | `hms-audit-worker-1` | 14% | 30% | 69 |
| 25 | `hms-db-1` | 19% | 52% | 93 |
| 25 | `hms-gateway-1` | 3% | 4% | 10 |
| 25 | `hms-keycloak-1` | 4% | 21% | 393 |
| 25 | `hms-monolith-async-1` | 61% | 155% | 338 |
| 25 | `hms-rabbitmq-1` | 8% | 20% | 114 |
| 50 | `hms-audit-worker-1` | 25% | 32% | 69 |
| 50 | `hms-db-1` | 38% | 96% | 127 |
| 50 | `hms-gateway-1` | 5% | 8% | 10 |
| 50 | `hms-keycloak-1` | 4% | 36% | 400 |
| 50 | `hms-monolith-async-1` | 116% | 229% | 346 |
| 50 | `hms-rabbitmq-1` | 12% | 25% | 117 |
| 100 | `hms-audit-worker-1` | 24% | 32% | 69 |
| 100 | `hms-db-1` | 62% | 107% | 166 |
| 100 | `hms-gateway-1` | 7% | 10% | 12 |
| 100 | `hms-keycloak-1` | 6% | 72% | 402 |
| 100 | `hms-monolith-async-1` | 181% | 232% | 367 |
| 100 | `hms-rabbitmq-1` | 13% | 25% | 116 |
| 200 | `hms-audit-worker-1` | 14% | 31% | 69 |
| 200 | `hms-db-1` | 90% | 110% | 212 |
| 200 | `hms-gateway-1` | 6% | 9% | 15 |
| 200 | `hms-keycloak-1` | 4% | 28% | 403 |
| 200 | `hms-monolith-async-1` | 192% | 234% | 395 |
| 200 | `hms-rabbitmq-1` | 10% | 29% | 116 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions/{id}/discharge` | 171 | 0 | 3600 | 5200 |
| `POST /admissions` | 186 | 0 | 3100 | 4500 |
| `POST /billing/accounts/{id}/payments` | 81 | 0 | 2300 | 3900 |
| `POST /appointments` | 259 | 0 | 2100 | 3400 |
| `GET /billing/accounts` | 229 | 0 | 1900 | 3300 |
| `POST /beds/{id}/status` | 168 | 0 | 1700 | 3100 |
| `GET /patients/{id}/fhir` | 277 | 0 | 1700 | 2900 |
| `GET /wards` | 382 | 0 | 1600 | 2900 |
| `POST /patients` | 258 | 0 | 1700 | 2900 |
| `GET /patients/{id}` | 715 | 0 | 1600 | 2800 |
| `GET /patients?q=` | 884 | 0 | 1500 | 2800 |
