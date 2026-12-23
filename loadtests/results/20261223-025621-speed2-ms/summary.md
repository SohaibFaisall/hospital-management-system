# Load test: ms, speed run 2 of 3

- Started: 2026-12-23T02:56:21  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine
- Version: `ms`
- Commit `23c462e`; the working tree was clean
- Image: `sha256:42c98c4cf0f1efabd84dd15949d0197739e33dfb26312d29fcd3fcbb5f0bc741`

| Container | CPUs | Memory MB |
|---|---:|---:|
| `admissions` | 0.6 | 224 |
| `audit` | 0.2 | 192 |
| `billing` | 0.3 | 192 |
| `billing-worker` | 0.2 | 128 |
| `db` | 1 | 1024 |
| `keycloak` | 1 | 1024 |
| `ms-audit-worker` | 0.3 | 128 |
| `ms-gateway` | 0.1 | 64 |
| `patients` | 0.7 | 480 |
| `rabbitmq` | 0.3 | 384 |
| `scheduling` | 0.3 | 256 |

| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 493 | 0 | 8.3 | 14 | 35 | 120 | 20% / 51% |
| 25 | 1282 | 0 | 21.6 | 12 | 30 | 230 | 21% / 32% |
| 50 | 2584 | 0 | 43.5 | 13 | 64 | 540 | 28% / 48% |
| 100 | 4096 | 0 | 68.7 | 240 | 860 | 1200 | 50% / 83% |
| 200 | 4042 | 107 | 67.8 | 2100 | 2900 | 3100 | 51% / 68% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-admissions-1` | 8% | 29% | 81 |
| 10 | `hms-audit-1` | 5% | 7% | 75 |
| 10 | `hms-billing-1` | 6% | 13% | 78 |
| 10 | `hms-billing-worker-1` | 1% | 4% | 70 |
| 10 | `hms-db-1` | 12% | 19% | 143 |
| 10 | `hms-keycloak-1` | 2% | 9% | 398 |
| 10 | `hms-ms-audit-worker-1` | 2% | 4% | 70 |
| 10 | `hms-ms-gateway-1` | 1% | 2% | 10 |
| 10 | `hms-patients-1` | 10% | 19% | 90 |
| 10 | `hms-rabbitmq-1` | 3% | 7% | 114 |
| 10 | `hms-scheduling-1` | 6% | 9% | 86 |
| 25 | `hms-admissions-1` | 11% | 29% | 81 |
| 25 | `hms-audit-1` | 4% | 5% | 75 |
| 25 | `hms-billing-1` | 7% | 10% | 78 |
| 25 | `hms-billing-worker-1` | 2% | 7% | 70 |
| 25 | `hms-db-1` | 14% | 22% | 140 |
| 25 | `hms-keycloak-1` | 2% | 17% | 405 |
| 25 | `hms-ms-audit-worker-1` | 6% | 12% | 70 |
| 25 | `hms-ms-gateway-1` | 2% | 2% | 10 |
| 25 | `hms-patients-1` | 17% | 22% | 91 |
| 25 | `hms-rabbitmq-1` | 4% | 9% | 108 |
| 25 | `hms-scheduling-1` | 6% | 12% | 87 |
| 50 | `hms-admissions-1` | 14% | 37% | 82 |
| 50 | `hms-audit-1` | 4% | 5% | 75 |
| 50 | `hms-billing-1` | 10% | 18% | 80 |
| 50 | `hms-billing-worker-1` | 4% | 11% | 70 |
| 50 | `hms-db-1` | 18% | 41% | 148 |
| 50 | `hms-keycloak-1` | 2% | 12% | 398 |
| 50 | `hms-ms-audit-worker-1` | 12% | 20% | 70 |
| 50 | `hms-ms-gateway-1` | 3% | 4% | 11 |
| 50 | `hms-patients-1` | 27% | 41% | 104 |
| 50 | `hms-rabbitmq-1` | 7% | 13% | 108 |
| 50 | `hms-scheduling-1` | 8% | 15% | 87 |
| 100 | `hms-admissions-1` | 28% | 57% | 83 |
| 100 | `hms-audit-1` | 4% | 7% | 75 |
| 100 | `hms-billing-1` | 20% | 30% | 84 |
| 100 | `hms-billing-worker-1` | 9% | 21% | 70 |
| 100 | `hms-db-1` | 45% | 63% | 167 |
| 100 | `hms-keycloak-1` | 2% | 13% | 405 |
| 100 | `hms-ms-audit-worker-1` | 25% | 32% | 70 |
| 100 | `hms-ms-gateway-1` | 4% | 6% | 12 |
| 100 | `hms-patients-1` | 62% | 73% | 109 |
| 100 | `hms-rabbitmq-1` | 12% | 20% | 115 |
| 100 | `hms-scheduling-1` | 14% | 24% | 88 |
| 200 | `hms-admissions-1` | 32% | 57% | 85 |
| 200 | `hms-audit-1` | 4% | 5% | 75 |
| 200 | `hms-billing-1` | 23% | 32% | 93 |
| 200 | `hms-billing-worker-1` | 9% | 20% | 70 |
| 200 | `hms-db-1` | 48% | 75% | 177 |
| 200 | `hms-keycloak-1` | 2% | 11% | 399 |
| 200 | `hms-ms-audit-worker-1` | 25% | 31% | 70 |
| 200 | `hms-ms-gateway-1` | 4% | 5% | 15 |
| 200 | `hms-patients-1` | 66% | 74% | 113 |
| 200 | `hms-rabbitmq-1` | 12% | 21% | 115 |
| 200 | `hms-scheduling-1` | 13% | 23% | 89 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}` | 782 | 0 | 2500 | 3000 |
| `GET /patients?q=` | 973 | 0 | 2500 | 3000 |
| `POST /patients` | 286 | 0 | 2600 | 3000 |
| `GET /patients/{id}/fhir` | 284 | 0 | 2500 | 2900 |
| `POST /billing/accounts/{id}/payments` | 104 | 0 | 710 | 2900 |
| `GET /billing/accounts` | 336 | 0 | 450 | 2400 |
| `POST /admissions` | 230 | 38 | 660 | 2100 |
| `POST /appointments` | 295 | 69 | 680 | 2000 |
| `GET /wards` | 373 | 0 | 17 | 240 |
| `POST /admissions/{id}/discharge` | 190 | 0 | 29 | 210 |
| `POST /beds/{id}/status` | 189 | 0 | 23 | 120 |
