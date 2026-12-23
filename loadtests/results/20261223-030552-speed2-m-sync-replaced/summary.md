# Load test: m-sync, speed run 2 of 3

- Started: 2026-12-23T03:05:52  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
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
| 10 | 499 | 0 | 8.4 | 19 | 47 | 77 | 21% / 70% |
| 25 | 1253 | 0 | 21.0 | 19 | 59 | 130 | 25% / 60% |
| 50 | 2493 | 0 | 42.0 | 16 | 51 | 560 | 24% / 44% |
| 100 | 5040 | 0 | 84.8 | 15 | 70 | 400 | 27% / 54% |
| 200 | 6713 | 0 | 112.3 | 540 | 1400 | 2000 | 54% / 89% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-db-1` | 5% | 14% | 88 |
| 10 | `hms-gateway-1` | 1% | 2% | 10 |
| 10 | `hms-keycloak-1` | 2% | 13% | 414 |
| 10 | `hms-monolith-1` | 15% | 29% | 345 |
| 25 | `hms-db-1` | 8% | 20% | 105 |
| 25 | `hms-gateway-1` | 2% | 5% | 10 |
| 25 | `hms-keycloak-1` | 3% | 25% | 415 |
| 25 | `hms-monolith-1` | 31% | 54% | 349 |
| 50 | `hms-db-1` | 12% | 58% | 122 |
| 50 | `hms-gateway-1` | 3% | 5% | 11 |
| 50 | `hms-keycloak-1` | 2% | 9% | 415 |
| 50 | `hms-monolith-1` | 48% | 95% | 355 |
| 100 | `hms-db-1` | 20% | 36% | 135 |
| 100 | `hms-gateway-1` | 5% | 6% | 12 |
| 100 | `hms-keycloak-1` | 2% | 22% | 415 |
| 100 | `hms-monolith-1` | 88% | 120% | 366 |
| 200 | `hms-db-1` | 55% | 94% | 221 |
| 200 | `hms-gateway-1` | 7% | 9% | 15 |
| 200 | `hms-keycloak-1` | 3% | 41% | 416 |
| 200 | `hms-monolith-1` | 179% | 239% | 398 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}` | 1299 | 0 | 680 | 1800 |
| `POST /admissions` | 313 | 0 | 740 | 1800 |
| `GET /patients/{id}/fhir` | 505 | 0 | 670 | 1700 |
| `POST /admissions/{id}/discharge` | 307 | 0 | 780 | 1700 |
| `POST /appointments` | 473 | 0 | 690 | 1600 |
| `POST /patients` | 508 | 0 | 680 | 1500 |
| `POST /beds/{id}/status` | 303 | 0 | 740 | 1400 |
| `POST /billing/accounts/{id}/payments` | 160 | 0 | 680 | 1300 |
| `GET /billing/accounts` | 506 | 0 | 77 | 1200 |
| `GET /patients?q=` | 1675 | 0 | 55 | 1100 |
| `GET /wards` | 664 | 0 | 62 | 950 |
