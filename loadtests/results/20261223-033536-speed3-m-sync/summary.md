# Load test: m-sync, speed run 3 of 3

- Started: 2026-12-23T03:35:36  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine
- Version: `m-sync`
- Commit `23c462e`; the working tree was clean
- Image: `sha256:42c98c4cf0f1efabd84dd15949d0197739e33dfb26312d29fcd3fcbb5f0bc741`

| Container | CPUs | Memory MB |
|---|---:|---:|
| `db` | 1 | 1024 |
| `gateway` | 0.2 | 64 |
| `keycloak` | 1 | 1024 |
| `monolith` | 2.8 | 1984 |

| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 512 | 0 | 8.6 | 18 | 40 | 54 | 14% / 25% |
| 25 | 1297 | 0 | 21.8 | 17 | 45 | 93 | 16% / 39% |
| 50 | 2515 | 0 | 42.4 | 13 | 40 | 320 | 19% / 42% |
| 100 | 5032 | 0 | 84.4 | 14 | 58 | 1100 | 27% / 49% |
| 200 | 7332 | 0 | 122.9 | 430 | 1100 | 1700 | 50% / 66% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-db-1` | 4% | 9% | 82 |
| 10 | `hms-gateway-1` | 1% | 2% | 10 |
| 10 | `hms-keycloak-1` | 2% | 12% | 407 |
| 10 | `hms-monolith-1` | 13% | 29% | 348 |
| 25 | `hms-db-1` | 8% | 20% | 105 |
| 25 | `hms-gateway-1` | 2% | 3% | 9 |
| 25 | `hms-keycloak-1` | 3% | 25% | 404 |
| 25 | `hms-monolith-1` | 28% | 50% | 341 |
| 50 | `hms-db-1` | 10% | 16% | 120 |
| 50 | `hms-gateway-1` | 3% | 3% | 10 |
| 50 | `hms-keycloak-1` | 2% | 26% | 405 |
| 50 | `hms-monolith-1` | 44% | 58% | 347 |
| 100 | `hms-db-1` | 18% | 64% | 135 |
| 100 | `hms-gateway-1` | 5% | 6% | 11 |
| 100 | `hms-keycloak-1` | 2% | 24% | 405 |
| 100 | `hms-monolith-1` | 79% | 106% | 358 |
| 200 | `hms-db-1` | 58% | 91% | 222 |
| 200 | `hms-gateway-1` | 7% | 9% | 15 |
| 200 | `hms-keycloak-1` | 3% | 19% | 405 |
| 200 | `hms-monolith-1` | 178% | 245% | 391 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /appointments` | 549 | 0 | 560 | 1400 |
| `POST /patients` | 535 | 0 | 550 | 1400 |
| `GET /patients/{id}` | 1445 | 0 | 540 | 1300 |
| `GET /patients/{id}/fhir` | 565 | 0 | 530 | 1300 |
| `POST /beds/{id}/status` | 348 | 0 | 620 | 1300 |
| `POST /billing/accounts/{id}/payments` | 174 | 0 | 590 | 1300 |
| `POST /admissions/{id}/discharge` | 349 | 0 | 670 | 1200 |
| `POST /admissions` | 354 | 0 | 590 | 1100 |
| `GET /patients?q=` | 1752 | 0 | 31 | 720 |
| `GET /billing/accounts` | 538 | 0 | 56 | 700 |
| `GET /wards` | 723 | 0 | 33 | 660 |
