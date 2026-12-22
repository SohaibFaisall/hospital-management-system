# Load test: m-sync, speed run 1 of 3

- Started: 2026-12-23T01:00:27  ·  commit `14b1fd2`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine
- Version: `m-sync`
- Commit `14b1fd2`; the working tree was clean
- Image: `sha256:42c98c4cf0f1efabd84dd15949d0197739e33dfb26312d29fcd3fcbb5f0bc741`

| Container | CPUs | Memory MB |
|---|---:|---:|
| `db` | 1 | 1024 |
| `gateway` | 0.2 | 64 |
| `keycloak` | 1 | 1024 |
| `monolith` | 2.8 | 1984 |

| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 528 | 0 | 8.9 | 17 | 42 | 60 | 20% / 54% |
| 25 | 1194 | 0 | 20.2 | 14 | 39 | 120 | 24% / 84% |
| 50 | 2535 | 0 | 42.6 | 15 | 44 | 540 | 21% / 47% |
| 100 | 4938 | 0 | 82.8 | 17 | 100 | 1800 | 31% / 56% |
| 200 | 6759 | 0 | 113.4 | 500 | 1300 | 1900 | 55% / 73% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-db-1` | 4% | 10% | 84 |
| 10 | `hms-gateway-1` | 1% | 5% | 13 |
| 10 | `hms-keycloak-1` | 3% | 22% | 457 |
| 10 | `hms-monolith-1` | 14% | 48% | 346 |
| 25 | `hms-db-1` | 7% | 19% | 104 |
| 25 | `hms-gateway-1` | 2% | 5% | 14 |
| 25 | `hms-keycloak-1` | 2% | 31% | 462 |
| 25 | `hms-monolith-1` | 24% | 59% | 348 |
| 50 | `hms-db-1` | 12% | 41% | 117 |
| 50 | `hms-gateway-1` | 3% | 4% | 14 |
| 50 | `hms-keycloak-1` | 2% | 14% | 471 |
| 50 | `hms-monolith-1` | 48% | 62% | 354 |
| 100 | `hms-db-1` | 22% | 98% | 192 |
| 100 | `hms-gateway-1` | 5% | 7% | 16 |
| 100 | `hms-keycloak-1` | 2% | 12% | 471 |
| 100 | `hms-monolith-1` | 85% | 138% | 365 |
| 200 | `hms-db-1` | 55% | 83% | 206 |
| 200 | `hms-gateway-1` | 6% | 8% | 19 |
| 200 | `hms-keycloak-1` | 4% | 36% | 478 |
| 200 | `hms-monolith-1` | 177% | 226% | 401 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}/fhir` | 532 | 0 | 670 | 1600 |
| `POST /admissions` | 325 | 0 | 680 | 1600 |
| `GET /patients/{id}` | 1353 | 0 | 640 | 1500 |
| `POST /admissions/{id}/discharge` | 322 | 0 | 790 | 1500 |
| `POST /appointments` | 513 | 0 | 630 | 1500 |
| `POST /billing/accounts/{id}/payments` | 163 | 0 | 650 | 1500 |
| `POST /patients` | 436 | 0 | 660 | 1500 |
| `POST /beds/{id}/status` | 318 | 0 | 680 | 1400 |
| `GET /billing/accounts` | 519 | 0 | 70 | 950 |
| `GET /wards` | 669 | 0 | 49 | 860 |
| `GET /patients?q=` | 1609 | 0 | 52 | 850 |
