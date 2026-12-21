# Load test: M-sync in Docker

- Started: 2026-12-21T15:24:28  ·  commit `e974d36`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine

| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 524 | 0 | 8.8 | 20 | 59 | 260 | 27% / 95% |
| 25 | 1006 | 0 | 17.8 | 17 | 83 | 200 | 50% / 100% |
| 50 | 2446 | 0 | 41.2 | 19 | 76 | 470 | 37% / 76% |
| 100 | 4386 | 0 | 73.7 | 63 | 920 | 1500 | 63% / 100% |
| 200 | 4432 | 0 | 73.9 | 1000 | 4000 | 6600 | 69% / 99% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-db-1` | 5% | 16% | 108 |
| 10 | `hms-gateway-1` | 1% | 5% | 14 |
| 10 | `hms-keycloak-1` | 3% | 15% | 505 |
| 10 | `hms-monolith-1` | 15% | 56% | 326 |
| 25 | `hms-db-1` | 9% | 39% | 112 |
| 25 | `hms-gateway-1` | 2% | 6% | 14 |
| 25 | `hms-keycloak-1` | 4% | 39% | 516 |
| 25 | `hms-monolith-1` | 29% | 72% | 324 |
| 50 | `hms-db-1` | 14% | 31% | 139 |
| 50 | `hms-gateway-1` | 3% | 5% | 15 |
| 50 | `hms-keycloak-1` | 4% | 50% | 521 |
| 50 | `hms-monolith-1` | 57% | 99% | 330 |
| 100 | `hms-db-1` | 47% | 90% | 204 |
| 100 | `hms-gateway-1` | 6% | 9% | 16 |
| 100 | `hms-keycloak-1` | 4% | 58% | 539 |
| 100 | `hms-monolith-1` | 144% | 212% | 350 |
| 200 | `hms-db-1` | 56% | 87% | 235 |
| 200 | `hms-gateway-1` | 6% | 9% | 20 |
| 200 | `hms-keycloak-1` | 4% | 36% | 534 |
| 200 | `hms-monolith-1` | 171% | 237% | 386 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions/{id}/discharge` | 193 | 0 | 1500 | 5900 |
| `GET /patients/{id}/fhir` | 324 | 0 | 1300 | 4600 |
| `GET /patients/{id}` | 819 | 0 | 1300 | 4200 |
| `POST /appointments` | 323 | 0 | 1400 | 4100 |
| `POST /beds/{id}/status` | 182 | 0 | 1400 | 4000 |
| `POST /patients` | 362 | 0 | 1400 | 4000 |
| `POST /admissions` | 203 | 0 | 1400 | 3900 |
| `GET /patients?q=` | 1107 | 0 | 280 | 3500 |
| `POST /billing/accounts/{id}/payments` | 107 | 0 | 1200 | 3500 |
| `GET /wards` | 484 | 0 | 400 | 3400 |
| `GET /billing/accounts` | 328 | 0 | 320 | 3200 |
