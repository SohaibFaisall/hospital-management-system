# Load test: m-sync, speed run 1 of 3

- Started: 2026-12-23T01:50:46  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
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
| 10 | 505 | 0 | 8.5 | 20 | 42 | 56 | 14% / 24% |
| 25 | 1266 | 0 | 21.2 | 16 | 40 | 130 | 16% / 26% |
| 50 | 2619 | 0 | 44.1 | 14 | 40 | 290 | 21% / 39% |
| 100 | 5016 | 0 | 84.2 | 18 | 130 | 1100 | 33% / 58% |
| 200 | 6890 | 0 | 115.3 | 510 | 1400 | 2000 | 52% / 68% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-db-1` | 4% | 10% | 79 |
| 10 | `hms-gateway-1` | 1% | 2% | 10 |
| 10 | `hms-keycloak-1` | 2% | 14% | 406 |
| 10 | `hms-monolith-1` | 13% | 24% | 340 |
| 25 | `hms-db-1` | 7% | 18% | 103 |
| 25 | `hms-gateway-1` | 2% | 3% | 10 |
| 25 | `hms-keycloak-1` | 2% | 14% | 406 |
| 25 | `hms-monolith-1` | 27% | 59% | 343 |
| 50 | `hms-db-1` | 10% | 18% | 122 |
| 50 | `hms-gateway-1` | 3% | 4% | 11 |
| 50 | `hms-keycloak-1` | 3% | 36% | 406 |
| 50 | `hms-monolith-1` | 47% | 71% | 350 |
| 100 | `hms-db-1` | 23% | 71% | 142 |
| 100 | `hms-gateway-1` | 5% | 7% | 12 |
| 100 | `hms-keycloak-1` | 2% | 20% | 413 |
| 100 | `hms-monolith-1` | 94% | 169% | 360 |
| 200 | `hms-db-1` | 54% | 91% | 212 |
| 200 | `hms-gateway-1` | 7% | 9% | 16 |
| 200 | `hms-keycloak-1` | 2% | 14% | 413 |
| 200 | `hms-monolith-1` | 177% | 228% | 395 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions` | 335 | 0 | 730 | 1800 |
| `POST /patients` | 478 | 0 | 610 | 1700 |
| `GET /patients/{id}` | 1342 | 0 | 640 | 1500 |
| `GET /patients/{id}/fhir` | 516 | 0 | 660 | 1500 |
| `POST /admissions/{id}/discharge` | 332 | 0 | 810 | 1500 |
| `POST /appointments` | 508 | 0 | 680 | 1500 |
| `POST /beds/{id}/status` | 326 | 0 | 710 | 1500 |
| `POST /billing/accounts/{id}/payments` | 167 | 0 | 690 | 1200 |
| `GET /patients?q=` | 1692 | 0 | 55 | 1000 |
| `GET /billing/accounts` | 516 | 0 | 70 | 910 |
| `GET /wards` | 678 | 0 | 49 | 900 |
