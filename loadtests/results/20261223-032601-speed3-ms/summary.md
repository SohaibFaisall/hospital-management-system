# Load test: ms, speed run 3 of 3

- Started: 2026-12-23T03:26:01  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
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
| 10 | 513 | 0 | 8.7 | 14 | 31 | 53 | 22% / 51% |
| 25 | 1274 | 0 | 21.5 | 12 | 30 | 330 | 22% / 51% |
| 50 | 2487 | 0 | 41.9 | 13 | 37 | 550 | 27% / 38% |
| 100 | 3984 | 0 | 66.8 | 290 | 810 | 1200 | 48% / 64% |
| 200 | 4106 | 72 | 68.8 | 2200 | 2700 | 2900 | 50% / 69% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-admissions-1` | 8% | 34% | 80 |
| 10 | `hms-audit-1` | 5% | 7% | 75 |
| 10 | `hms-billing-1` | 6% | 9% | 77 |
| 10 | `hms-billing-worker-1` | 1% | 2% | 70 |
| 10 | `hms-db-1` | 12% | 17% | 130 |
| 10 | `hms-keycloak-1` | 2% | 20% | 400 |
| 10 | `hms-ms-audit-worker-1` | 2% | 5% | 70 |
| 10 | `hms-ms-gateway-1` | 1% | 3% | 10 |
| 10 | `hms-patients-1` | 10% | 15% | 95 |
| 10 | `hms-rabbitmq-1` | 3% | 7% | 150 |
| 10 | `hms-scheduling-1` | 6% | 9% | 86 |
| 25 | `hms-admissions-1` | 10% | 40% | 80 |
| 25 | `hms-audit-1` | 4% | 5% | 75 |
| 25 | `hms-billing-1` | 7% | 10% | 78 |
| 25 | `hms-billing-worker-1` | 2% | 9% | 70 |
| 25 | `hms-db-1` | 13% | 21% | 136 |
| 25 | `hms-keycloak-1` | 2% | 17% | 402 |
| 25 | `hms-ms-audit-worker-1` | 6% | 12% | 70 |
| 25 | `hms-ms-gateway-1` | 1% | 3% | 10 |
| 25 | `hms-patients-1` | 16% | 23% | 96 |
| 25 | `hms-rabbitmq-1` | 4% | 10% | 144 |
| 25 | `hms-scheduling-1` | 6% | 9% | 86 |
| 50 | `hms-admissions-1` | 14% | 44% | 81 |
| 50 | `hms-audit-1` | 4% | 4% | 76 |
| 50 | `hms-billing-1` | 10% | 14% | 79 |
| 50 | `hms-billing-worker-1` | 3% | 10% | 70 |
| 50 | `hms-db-1` | 17% | 31% | 146 |
| 50 | `hms-keycloak-1` | 2% | 17% | 394 |
| 50 | `hms-ms-audit-worker-1` | 11% | 22% | 70 |
| 50 | `hms-ms-gateway-1` | 2% | 4% | 11 |
| 50 | `hms-patients-1` | 24% | 31% | 108 |
| 50 | `hms-rabbitmq-1` | 7% | 13% | 150 |
| 50 | `hms-scheduling-1` | 7% | 13% | 87 |
| 100 | `hms-admissions-1` | 31% | 61% | 83 |
| 100 | `hms-audit-1` | 4% | 5% | 75 |
| 100 | `hms-billing-1` | 18% | 32% | 84 |
| 100 | `hms-billing-worker-1` | 9% | 19% | 70 |
| 100 | `hms-db-1` | 48% | 68% | 170 |
| 100 | `hms-keycloak-1` | 3% | 15% | 400 |
| 100 | `hms-ms-audit-worker-1` | 23% | 31% | 70 |
| 100 | `hms-ms-gateway-1` | 4% | 6% | 12 |
| 100 | `hms-patients-1` | 62% | 75% | 114 |
| 100 | `hms-rabbitmq-1` | 11% | 20% | 150 |
| 100 | `hms-scheduling-1` | 13% | 20% | 87 |
| 200 | `hms-admissions-1` | 30% | 52% | 86 |
| 200 | `hms-audit-1` | 5% | 6% | 75 |
| 200 | `hms-billing-1` | 21% | 32% | 85 |
| 200 | `hms-billing-worker-1` | 8% | 16% | 70 |
| 200 | `hms-db-1` | 41% | 59% | 176 |
| 200 | `hms-keycloak-1` | 3% | 14% | 401 |
| 200 | `hms-ms-audit-worker-1` | 24% | 30% | 70 |
| 200 | `hms-ms-gateway-1` | 4% | 7% | 15 |
| 200 | `hms-patients-1` | 66% | 73% | 116 |
| 200 | `hms-rabbitmq-1` | 12% | 20% | 151 |
| 200 | `hms-scheduling-1` | 14% | 27% | 89 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}` | 818 | 0 | 2400 | 2800 |
| `GET /patients/{id}/fhir` | 298 | 0 | 2400 | 2800 |
| `GET /patients?q=` | 1021 | 0 | 2400 | 2800 |
| `POST /patients` | 276 | 0 | 2500 | 2800 |
| `POST /admissions` | 208 | 44 | 680 | 2100 |
| `POST /appointments` | 305 | 28 | 600 | 2000 |
| `POST /billing/accounts/{id}/payments` | 111 | 0 | 100 | 770 |
| `GET /billing/accounts` | 315 | 0 | 120 | 550 |
| `GET /wards` | 428 | 0 | 16 | 450 |
| `POST /admissions/{id}/discharge` | 163 | 0 | 31 | 180 |
| `POST /beds/{id}/status` | 163 | 0 | 19 | 150 |
