# Load test: ms, speed run 1 of 3

- Started: 2026-12-23T01:23:46  ·  commit `14b1fd2`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine
- Version: `ms`
- Commit `14b1fd2`; the working tree was clean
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
| 10 | 481 | 0 | 8.2 | 18 | 74 | 360 | 50% / 100% |
| 25 | 1252 | 0 | 21.1 | 13 | 61 | 360 | 30% / 85% |
| 50 | 2192 | 5 | 36.7 | 20 | 650 | 2700 | 54% / 100% |
| 100 | 2774 | 0 | 46.6 | 910 | 1600 | 2300 | 71% / 100% |
| 200 | 3026 | 128 | 50.9 | 3300 | 4400 | 4800 | 69% / 99% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-admissions-1` | 9% | 18% | 79 |
| 10 | `hms-audit-1` | 6% | 11% | 73 |
| 10 | `hms-billing-1` | 7% | 12% | 76 |
| 10 | `hms-billing-worker-1` | 1% | 5% | 68 |
| 10 | `hms-db-1` | 14% | 29% | 129 |
| 10 | `hms-keycloak-1` | 4% | 25% | 408 |
| 10 | `hms-ms-audit-worker-1` | 4% | 9% | 68 |
| 10 | `hms-ms-gateway-1` | 1% | 3% | 11 |
| 10 | `hms-patients-1` | 13% | 29% | 42 |
| 10 | `hms-rabbitmq-1` | 4% | 15% | 99 |
| 10 | `hms-scheduling-1` | 7% | 20% | 84 |
| 25 | `hms-admissions-1` | 11% | 39% | 79 |
| 25 | `hms-audit-1` | 4% | 7% | 73 |
| 25 | `hms-billing-1` | 7% | 14% | 76 |
| 25 | `hms-billing-worker-1` | 2% | 8% | 68 |
| 25 | `hms-db-1` | 14% | 28% | 139 |
| 25 | `hms-keycloak-1` | 2% | 14% | 406 |
| 25 | `hms-ms-audit-worker-1` | 7% | 15% | 69 |
| 25 | `hms-ms-gateway-1` | 2% | 3% | 10 |
| 25 | `hms-patients-1` | 17% | 36% | 43 |
| 25 | `hms-rabbitmq-1` | 5% | 12% | 99 |
| 25 | `hms-scheduling-1` | 7% | 13% | 84 |
| 50 | `hms-admissions-1` | 17% | 48% | 80 |
| 50 | `hms-audit-1` | 5% | 13% | 74 |
| 50 | `hms-billing-1` | 12% | 29% | 78 |
| 50 | `hms-billing-worker-1` | 4% | 12% | 69 |
| 50 | `hms-db-1` | 24% | 56% | 154 |
| 50 | `hms-keycloak-1` | 6% | 101% | 407 |
| 50 | `hms-ms-audit-worker-1` | 14% | 29% | 69 |
| 50 | `hms-ms-gateway-1` | 3% | 7% | 11 |
| 50 | `hms-patients-1` | 35% | 70% | 77 |
| 50 | `hms-rabbitmq-1` | 8% | 18% | 99 |
| 50 | `hms-scheduling-1` | 11% | 24% | 84 |
| 100 | `hms-admissions-1` | 29% | 62% | 81 |
| 100 | `hms-audit-1` | 6% | 10% | 74 |
| 100 | `hms-billing-1` | 19% | 31% | 82 |
| 100 | `hms-billing-worker-1` | 7% | 17% | 68 |
| 100 | `hms-db-1` | 52% | 78% | 166 |
| 100 | `hms-keycloak-1` | 3% | 16% | 407 |
| 100 | `hms-ms-audit-worker-1` | 25% | 32% | 69 |
| 100 | `hms-ms-gateway-1` | 4% | 6% | 12 |
| 100 | `hms-patients-1` | 62% | 74% | 83 |
| 100 | `hms-rabbitmq-1` | 10% | 21% | 105 |
| 100 | `hms-scheduling-1` | 14% | 23% | 86 |
| 200 | `hms-admissions-1` | 27% | 47% | 84 |
| 200 | `hms-audit-1` | 6% | 8% | 74 |
| 200 | `hms-billing-1` | 24% | 33% | 86 |
| 200 | `hms-billing-worker-1` | 6% | 14% | 69 |
| 200 | `hms-db-1` | 48% | 93% | 176 |
| 200 | `hms-keycloak-1` | 5% | 63% | 407 |
| 200 | `hms-ms-audit-worker-1` | 25% | 31% | 69 |
| 200 | `hms-ms-gateway-1` | 4% | 6% | 16 |
| 200 | `hms-patients-1` | 65% | 73% | 84 |
| 200 | `hms-rabbitmq-1` | 11% | 19% | 105 |
| 200 | `hms-scheduling-1` | 15% | 23% | 88 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}/fhir` | 208 | 0 | 4000 | 4700 |
| `GET /patients/{id}` | 601 | 0 | 4000 | 4600 |
| `POST /patients` | 219 | 0 | 4000 | 4600 |
| `GET /patients?q=` | 704 | 0 | 3900 | 4500 |
| `GET /billing/accounts` | 255 | 0 | 460 | 2400 |
| `POST /admissions` | 162 | 54 | 950 | 2200 |
| `POST /appointments` | 236 | 74 | 910 | 2000 |
| `POST /billing/accounts/{id}/payments` | 97 | 0 | 700 | 2000 |
| `GET /wards` | 332 | 0 | 27 | 600 |
| `POST /admissions/{id}/discharge` | 106 | 0 | 46 | 240 |
| `POST /beds/{id}/status` | 106 | 0 | 40 | 100 |
