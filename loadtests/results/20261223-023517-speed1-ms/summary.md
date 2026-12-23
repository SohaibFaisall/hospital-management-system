# Load test: ms, speed run 1 of 3

- Started: 2026-12-23T02:35:17  ·  commit `23c462e`  ·  60 s per step, after a 20 s warm-up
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
| 10 | 478 | 0 | 8.1 | 13 | 34 | 390 | 20% / 50% |
| 25 | 1263 | 0 | 21.3 | 12 | 33 | 430 | 24% / 56% |
| 50 | 2502 | 0 | 42.0 | 15 | 76 | 550 | 35% / 70% |
| 100 | 3847 | 0 | 64.5 | 320 | 880 | 1100 | 48% / 60% |
| 200 | 4141 | 70 | 69.5 | 2200 | 2900 | 3200 | 51% / 96% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-admissions-1` | 8% | 37% | 79 |
| 10 | `hms-audit-1` | 5% | 6% | 74 |
| 10 | `hms-billing-1` | 6% | 8% | 76 |
| 10 | `hms-billing-worker-1` | 1% | 3% | 68 |
| 10 | `hms-db-1` | 11% | 17% | 127 |
| 10 | `hms-keycloak-1` | 2% | 8% | 407 |
| 10 | `hms-ms-audit-worker-1` | 2% | 5% | 68 |
| 10 | `hms-ms-gateway-1` | 1% | 3% | 11 |
| 10 | `hms-patients-1` | 10% | 15% | 69 |
| 10 | `hms-rabbitmq-1` | 3% | 8% | 97 |
| 10 | `hms-scheduling-1` | 6% | 9% | 84 |
| 25 | `hms-admissions-1` | 9% | 34% | 80 |
| 25 | `hms-audit-1` | 4% | 6% | 73 |
| 25 | `hms-billing-1` | 7% | 13% | 77 |
| 25 | `hms-billing-worker-1` | 2% | 5% | 69 |
| 25 | `hms-db-1` | 13% | 21% | 137 |
| 25 | `hms-keycloak-1` | 2% | 15% | 408 |
| 25 | `hms-ms-audit-worker-1` | 6% | 13% | 68 |
| 25 | `hms-ms-gateway-1` | 2% | 3% | 11 |
| 25 | `hms-patients-1` | 16% | 24% | 71 |
| 25 | `hms-rabbitmq-1` | 4% | 13% | 104 |
| 25 | `hms-scheduling-1` | 7% | 11% | 84 |
| 50 | `hms-admissions-1` | 16% | 35% | 80 |
| 50 | `hms-audit-1` | 4% | 6% | 73 |
| 50 | `hms-billing-1` | 10% | 16% | 79 |
| 50 | `hms-billing-worker-1` | 4% | 11% | 68 |
| 50 | `hms-db-1` | 20% | 45% | 148 |
| 50 | `hms-keycloak-1` | 2% | 10% | 412 |
| 50 | `hms-ms-audit-worker-1` | 12% | 20% | 68 |
| 50 | `hms-ms-gateway-1` | 3% | 4% | 10 |
| 50 | `hms-patients-1` | 27% | 48% | 78 |
| 50 | `hms-rabbitmq-1` | 8% | 16% | 102 |
| 50 | `hms-scheduling-1` | 8% | 15% | 85 |
| 100 | `hms-admissions-1` | 26% | 61% | 81 |
| 100 | `hms-audit-1` | 4% | 5% | 74 |
| 100 | `hms-billing-1` | 20% | 32% | 83 |
| 100 | `hms-billing-worker-1` | 7% | 13% | 68 |
| 100 | `hms-db-1` | 47% | 73% | 164 |
| 100 | `hms-keycloak-1` | 2% | 10% | 406 |
| 100 | `hms-ms-audit-worker-1` | 23% | 31% | 68 |
| 100 | `hms-ms-gateway-1` | 4% | 5% | 12 |
| 100 | `hms-patients-1` | 63% | 72% | 85 |
| 100 | `hms-rabbitmq-1` | 11% | 20% | 103 |
| 100 | `hms-scheduling-1` | 14% | 23% | 85 |
| 200 | `hms-admissions-1` | 30% | 48% | 82 |
| 200 | `hms-audit-1` | 4% | 6% | 74 |
| 200 | `hms-billing-1` | 22% | 32% | 90 |
| 200 | `hms-billing-worker-1` | 8% | 16% | 68 |
| 200 | `hms-db-1` | 46% | 68% | 173 |
| 200 | `hms-keycloak-1` | 2% | 13% | 406 |
| 200 | `hms-ms-audit-worker-1` | 25% | 31% | 69 |
| 200 | `hms-ms-gateway-1` | 4% | 5% | 15 |
| 200 | `hms-patients-1` | 65% | 71% | 87 |
| 200 | `hms-rabbitmq-1` | 11% | 19% | 105 |
| 200 | `hms-scheduling-1` | 13% | 21% | 87 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}/fhir` | 276 | 0 | 2500 | 3100 |
| `POST /billing/accounts/{id}/payments` | 123 | 0 | 220 | 3100 |
| `GET /patients/{id}` | 793 | 0 | 2500 | 3000 |
| `GET /patients?q=` | 964 | 0 | 2500 | 3000 |
| `POST /patients` | 301 | 0 | 2500 | 3000 |
| `GET /billing/accounts` | 321 | 0 | 200 | 2500 |
| `POST /admissions` | 239 | 35 | 650 | 2000 |
| `POST /appointments` | 304 | 35 | 640 | 2000 |
| `GET /wards` | 412 | 0 | 17 | 340 |
| `POST /admissions/{id}/discharge` | 204 | 0 | 32 | 130 |
| `POST /beds/{id}/status` | 204 | 0 | 18 | 98 |
