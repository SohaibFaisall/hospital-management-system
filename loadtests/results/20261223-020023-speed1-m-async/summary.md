# Load test: m-async, speed run 1 of 3

- Started: 2026-12-23T02:00:23  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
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
| 10 | 509 | 0 | 8.6 | 15 | 33 | 50 | 17% / 29% |
| 25 | 1301 | 0 | 21.9 | 12 | 32 | 110 | 18% / 28% |
| 50 | 2543 | 0 | 42.8 | 11 | 33 | 330 | 23% / 50% |
| 100 | 5025 | 0 | 84.3 | 15 | 58 | 430 | 39% / 61% |
| 200 | 6623 | 0 | 111.2 | 490 | 1500 | 2000 | 55% / 67% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-audit-worker-1` | 3% | 7% | 71 |
| 10 | `hms-db-1` | 7% | 12% | 99 |
| 10 | `hms-gateway-1` | 1% | 2% | 12 |
| 10 | `hms-keycloak-1` | 2% | 15% | 414 |
| 10 | `hms-monolith-async-1` | 19% | 39% | 386 |
| 10 | `hms-rabbitmq-1` | 3% | 7% | 143 |
| 25 | `hms-audit-worker-1` | 6% | 9% | 71 |
| 25 | `hms-db-1` | 10% | 20% | 117 |
| 25 | `hms-gateway-1` | 2% | 3% | 13 |
| 25 | `hms-keycloak-1` | 2% | 17% | 420 |
| 25 | `hms-monolith-async-1` | 32% | 53% | 387 |
| 25 | `hms-rabbitmq-1` | 4% | 9% | 143 |
| 50 | `hms-audit-worker-1` | 12% | 21% | 71 |
| 50 | `hms-db-1` | 14% | 25% | 132 |
| 50 | `hms-gateway-1` | 3% | 4% | 13 |
| 50 | `hms-keycloak-1` | 2% | 13% | 421 |
| 50 | `hms-monolith-async-1` | 47% | 70% | 391 |
| 50 | `hms-rabbitmq-1` | 6% | 11% | 143 |
| 100 | `hms-audit-worker-1` | 24% | 31% | 72 |
| 100 | `hms-db-1` | 28% | 66% | 146 |
| 100 | `hms-gateway-1` | 6% | 7% | 14 |
| 100 | `hms-keycloak-1` | 2% | 11% | 421 |
| 100 | `hms-monolith-async-1` | 98% | 136% | 396 |
| 100 | `hms-rabbitmq-1` | 10% | 19% | 143 |
| 200 | `hms-audit-worker-1` | 9% | 31% | 72 |
| 200 | `hms-db-1` | 92% | 106% | 235 |
| 200 | `hms-gateway-1` | 6% | 8% | 18 |
| 200 | `hms-keycloak-1` | 2% | 9% | 421 |
| 200 | `hms-monolith-async-1` | 196% | 223% | 443 |
| 200 | `hms-rabbitmq-1` | 9% | 16% | 148 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions/{id}/discharge` | 301 | 0 | 1500 | 2300 |
| `POST /admissions` | 308 | 0 | 1300 | 2200 |
| `POST /billing/accounts/{id}/payments` | 134 | 0 | 880 | 1400 |
| `GET /billing/accounts` | 449 | 0 | 580 | 1300 |
| `POST /appointments` | 523 | 0 | 660 | 1300 |
| `GET /patients/{id}` | 1332 | 0 | 460 | 1100 |
| `GET /patients/{id}/fhir` | 492 | 0 | 470 | 1000 |
| `POST /patients` | 500 | 0 | 490 | 1000 |
| `GET /patients?q=` | 1576 | 0 | 360 | 930 |
| `POST /beds/{id}/status` | 299 | 0 | 490 | 920 |
| `GET /wards` | 709 | 0 | 390 | 890 |
