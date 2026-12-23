# Load test: m-sync, speed run 2 of 3

- Started: 2026-12-23T03:15:16  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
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
| 10 | 484 | 0 | 8.1 | 20 | 42 | 54 | 15% / 36% |
| 25 | 1227 | 0 | 20.6 | 16 | 45 | 120 | 18% / 53% |
| 50 | 2572 | 0 | 43.3 | 14 | 41 | 160 | 23% / 43% |
| 100 | 4937 | 0 | 83.1 | 17 | 96 | 1300 | 32% / 73% |
| 200 | 6637 | 0 | 111.2 | 580 | 1400 | 1800 | 52% / 67% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-db-1` | 4% | 11% | 92 |
| 10 | `hms-gateway-1` | 1% | 3% | 13 |
| 10 | `hms-keycloak-1` | 2% | 14% | 415 |
| 10 | `hms-monolith-1` | 14% | 43% | 365 |
| 25 | `hms-db-1` | 7% | 12% | 110 |
| 25 | `hms-gateway-1` | 2% | 3% | 13 |
| 25 | `hms-keycloak-1` | 2% | 15% | 415 |
| 25 | `hms-monolith-1` | 27% | 37% | 367 |
| 50 | `hms-db-1` | 10% | 20% | 124 |
| 50 | `hms-gateway-1` | 3% | 4% | 13 |
| 50 | `hms-keycloak-1` | 2% | 16% | 422 |
| 50 | `hms-monolith-1` | 44% | 63% | 371 |
| 100 | `hms-db-1` | 21% | 91% | 168 |
| 100 | `hms-gateway-1` | 5% | 7% | 14 |
| 100 | `hms-keycloak-1` | 2% | 12% | 429 |
| 100 | `hms-monolith-1` | 92% | 144% | 382 |
| 200 | `hms-db-1` | 57% | 93% | 223 |
| 200 | `hms-gateway-1` | 7% | 8% | 18 |
| 200 | `hms-keycloak-1` | 2% | 14% | 423 |
| 200 | `hms-monolith-1` | 183% | 239% | 417 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /appointments` | 459 | 0 | 730 | 1600 |
| `GET /patients/{id}` | 1292 | 0 | 710 | 1500 |
| `GET /patients/{id}/fhir` | 466 | 0 | 720 | 1500 |
| `POST /admissions` | 340 | 0 | 750 | 1500 |
| `POST /admissions/{id}/discharge` | 336 | 0 | 860 | 1500 |
| `POST /beds/{id}/status` | 327 | 0 | 760 | 1500 |
| `POST /billing/accounts/{id}/payments` | 159 | 0 | 760 | 1500 |
| `POST /patients` | 449 | 0 | 700 | 1500 |
| `GET /billing/accounts` | 467 | 0 | 100 | 1000 |
| `GET /wards` | 641 | 0 | 59 | 990 |
| `GET /patients?q=` | 1701 | 0 | 85 | 970 |
