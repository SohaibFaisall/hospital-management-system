# Load test: ms, speed run 1 of 3

- Started: 2026-12-23T02:11:43  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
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
| 10 | 526 | 0 | 8.9 | 13 | 34 | 330 | 19% / 44% |
| 25 | 1306 | 0 | 22.0 | 12 | 29 | 230 | 21% / 33% |
| 50 | 2467 | 0 | 41.6 | 18 | 93 | 600 | 50% / 73% |
| 100 | 3395 | 0 | 56.9 | 410 | 1800 | 2400 | 66% / 100% |
| 200 | 3308 | 185 | 55.9 | 2500 | 4500 | 4700 | 71% / 100% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-admissions-1` | 8% | 27% | 81 |
| 10 | `hms-audit-1` | 5% | 6% | 75 |
| 10 | `hms-billing-1` | 6% | 13% | 78 |
| 10 | `hms-billing-worker-1` | 1% | 3% | 70 |
| 10 | `hms-db-1` | 11% | 20% | 129 |
| 10 | `hms-keycloak-1` | 2% | 13% | 409 |
| 10 | `hms-ms-audit-worker-1` | 2% | 6% | 70 |
| 10 | `hms-ms-gateway-1` | 1% | 2% | 10 |
| 10 | `hms-patients-1` | 11% | 19% | 92 |
| 10 | `hms-rabbitmq-1` | 3% | 8% | 109 |
| 10 | `hms-scheduling-1` | 6% | 8% | 85 |
| 25 | `hms-admissions-1` | 10% | 29% | 81 |
| 25 | `hms-audit-1` | 4% | 5% | 75 |
| 25 | `hms-billing-1` | 7% | 12% | 80 |
| 25 | `hms-billing-worker-1` | 2% | 6% | 70 |
| 25 | `hms-db-1` | 13% | 18% | 138 |
| 25 | `hms-keycloak-1` | 2% | 10% | 409 |
| 25 | `hms-ms-audit-worker-1` | 6% | 10% | 70 |
| 25 | `hms-ms-gateway-1` | 2% | 2% | 10 |
| 25 | `hms-patients-1` | 16% | 21% | 92 |
| 25 | `hms-rabbitmq-1` | 4% | 10% | 109 |
| 25 | `hms-scheduling-1` | 6% | 9% | 85 |
| 50 | `hms-admissions-1` | 18% | 45% | 81 |
| 50 | `hms-audit-1` | 4% | 5% | 75 |
| 50 | `hms-billing-1` | 11% | 20% | 80 |
| 50 | `hms-billing-worker-1` | 5% | 13% | 70 |
| 50 | `hms-db-1` | 22% | 36% | 148 |
| 50 | `hms-keycloak-1` | 2% | 12% | 410 |
| 50 | `hms-ms-audit-worker-1` | 15% | 25% | 70 |
| 50 | `hms-ms-gateway-1` | 3% | 4% | 10 |
| 50 | `hms-patients-1` | 33% | 62% | 105 |
| 50 | `hms-rabbitmq-1` | 8% | 17% | 115 |
| 50 | `hms-scheduling-1` | 9% | 15% | 85 |
| 100 | `hms-admissions-1` | 32% | 52% | 83 |
| 100 | `hms-audit-1` | 6% | 11% | 75 |
| 100 | `hms-billing-1` | 21% | 31% | 84 |
| 100 | `hms-billing-worker-1` | 9% | 18% | 70 |
| 100 | `hms-db-1` | 51% | 85% | 166 |
| 100 | `hms-keycloak-1` | 3% | 13% | 418 |
| 100 | `hms-ms-audit-worker-1` | 25% | 31% | 70 |
| 100 | `hms-ms-gateway-1` | 4% | 7% | 13 |
| 100 | `hms-patients-1` | 64% | 75% | 111 |
| 100 | `hms-rabbitmq-1` | 12% | 26% | 117 |
| 100 | `hms-scheduling-1` | 14% | 28% | 86 |
| 200 | `hms-admissions-1` | 24% | 36% | 84 |
| 200 | `hms-audit-1` | 5% | 7% | 75 |
| 200 | `hms-billing-1` | 21% | 32% | 87 |
| 200 | `hms-billing-worker-1` | 5% | 13% | 70 |
| 200 | `hms-db-1` | 42% | 84% | 173 |
| 200 | `hms-keycloak-1` | 4% | 24% | 422 |
| 200 | `hms-ms-audit-worker-1` | 22% | 31% | 70 |
| 200 | `hms-ms-gateway-1` | 4% | 5% | 16 |
| 200 | `hms-patients-1` | 63% | 74% | 112 |
| 200 | `hms-rabbitmq-1` | 10% | 20% | 110 |
| 200 | `hms-scheduling-1` | 13% | 23% | 87 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}` | 637 | 0 | 2800 | 4600 |
| `GET /patients/{id}/fhir` | 217 | 0 | 2800 | 4600 |
| `GET /patients?q=` | 832 | 0 | 2900 | 4600 |
| `POST /patients` | 240 | 0 | 3000 | 4600 |
| `POST /billing/accounts/{id}/payments` | 93 | 0 | 400 | 2400 |
| `POST /appointments` | 258 | 115 | 1200 | 2200 |
| `POST /admissions` | 177 | 70 | 910 | 2100 |
| `GET /billing/accounts` | 254 | 0 | 200 | 1900 |
| `GET /wards` | 386 | 0 | 22 | 200 |
| `POST /admissions/{id}/discharge` | 107 | 0 | 33 | 170 |
| `POST /beds/{id}/status` | 107 | 0 | 26 | 170 |
