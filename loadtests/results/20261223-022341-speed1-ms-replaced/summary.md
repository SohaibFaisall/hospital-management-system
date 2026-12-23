# Load test: ms, speed run 1 of 3

- Started: 2026-12-23T02:23:41  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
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
| 10 | 505 | 0 | 8.5 | 12 | 29 | 120 | 18% / 33% |
| 25 | 1320 | 0 | 22.2 | 12 | 30 | 240 | 22% / 42% |
| 50 | 2528 | 0 | 42.6 | 13 | 65 | 520 | 31% / 83% |
| 100 | 3224 | 0 | 54.2 | 630 | 1300 | 1700 | 63% / 94% |
| 200 | 3337 | 173 | 55.6 | 2500 | 4200 | 4500 | 63% / 100% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-admissions-1` | 7% | 29% | 80 |
| 10 | `hms-audit-1` | 5% | 7% | 75 |
| 10 | `hms-billing-1` | 5% | 8% | 77 |
| 10 | `hms-billing-worker-1` | 0% | 3% | 70 |
| 10 | `hms-db-1` | 11% | 17% | 134 |
| 10 | `hms-keycloak-1` | 2% | 19% | 397 |
| 10 | `hms-ms-audit-worker-1` | 2% | 6% | 70 |
| 10 | `hms-ms-gateway-1` | 1% | 2% | 10 |
| 10 | `hms-patients-1` | 11% | 17% | 96 |
| 10 | `hms-rabbitmq-1` | 3% | 6% | 104 |
| 10 | `hms-scheduling-1` | 6% | 9% | 85 |
| 25 | `hms-admissions-1` | 10% | 27% | 81 |
| 25 | `hms-audit-1` | 4% | 5% | 75 |
| 25 | `hms-billing-1` | 6% | 12% | 79 |
| 25 | `hms-billing-worker-1` | 2% | 7% | 70 |
| 25 | `hms-db-1` | 13% | 22% | 140 |
| 25 | `hms-keycloak-1` | 2% | 15% | 397 |
| 25 | `hms-ms-audit-worker-1` | 6% | 13% | 70 |
| 25 | `hms-ms-gateway-1` | 1% | 2% | 10 |
| 25 | `hms-patients-1` | 16% | 21% | 98 |
| 25 | `hms-rabbitmq-1` | 4% | 9% | 105 |
| 25 | `hms-scheduling-1` | 6% | 9% | 85 |
| 50 | `hms-admissions-1` | 15% | 48% | 81 |
| 50 | `hms-audit-1` | 4% | 7% | 75 |
| 50 | `hms-billing-1` | 10% | 18% | 80 |
| 50 | `hms-billing-worker-1` | 4% | 9% | 70 |
| 50 | `hms-db-1` | 17% | 27% | 147 |
| 50 | `hms-keycloak-1` | 2% | 18% | 404 |
| 50 | `hms-ms-audit-worker-1` | 11% | 19% | 70 |
| 50 | `hms-ms-gateway-1` | 2% | 4% | 11 |
| 50 | `hms-patients-1` | 25% | 36% | 111 |
| 50 | `hms-rabbitmq-1` | 7% | 16% | 111 |
| 50 | `hms-scheduling-1` | 7% | 12% | 85 |
| 100 | `hms-admissions-1` | 27% | 61% | 83 |
| 100 | `hms-audit-1` | 5% | 7% | 76 |
| 100 | `hms-billing-1` | 20% | 32% | 82 |
| 100 | `hms-billing-worker-1` | 8% | 20% | 70 |
| 100 | `hms-db-1` | 46% | 77% | 159 |
| 100 | `hms-keycloak-1` | 5% | 50% | 404 |
| 100 | `hms-ms-audit-worker-1` | 22% | 31% | 70 |
| 100 | `hms-ms-gateway-1` | 4% | 5% | 12 |
| 100 | `hms-patients-1` | 62% | 74% | 116 |
| 100 | `hms-rabbitmq-1` | 11% | 22% | 111 |
| 100 | `hms-scheduling-1` | 14% | 26% | 86 |
| 200 | `hms-admissions-1` | 25% | 50% | 85 |
| 200 | `hms-audit-1` | 5% | 10% | 76 |
| 200 | `hms-billing-1` | 20% | 32% | 84 |
| 200 | `hms-billing-worker-1` | 7% | 20% | 71 |
| 200 | `hms-db-1` | 43% | 73% | 164 |
| 200 | `hms-keycloak-1` | 4% | 36% | 410 |
| 200 | `hms-ms-audit-worker-1` | 22% | 30% | 70 |
| 200 | `hms-ms-gateway-1` | 4% | 5% | 15 |
| 200 | `hms-patients-1` | 64% | 75% | 118 |
| 200 | `hms-rabbitmq-1` | 11% | 20% | 111 |
| 200 | `hms-scheduling-1` | 13% | 21% | 88 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}` | 697 | 0 | 3000 | 4400 |
| `POST /patients` | 240 | 0 | 3000 | 4400 |
| `GET /patients/{id}/fhir` | 245 | 0 | 2900 | 4300 |
| `GET /patients?q=` | 858 | 0 | 3000 | 4300 |
| `POST /admissions` | 170 | 60 | 1000 | 2100 |
| `POST /appointments` | 264 | 113 | 990 | 2100 |
| `POST /billing/accounts/{id}/payments` | 72 | 0 | 300 | 1300 |
| `GET /billing/accounts` | 252 | 0 | 210 | 1200 |
| `GET /wards` | 327 | 0 | 18 | 540 |
| `POST /admissions/{id}/discharge` | 106 | 0 | 46 | 210 |
| `POST /beds/{id}/status` | 106 | 0 | 31 | 200 |
