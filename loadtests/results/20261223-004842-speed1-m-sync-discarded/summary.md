# Load test: m-sync, speed run 1 of 3

- Started: 2026-12-23T00:48:42  ·  commit `14b1fd2`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine
- Version: `m-sync`
- Commit `14b1fd2`; the working tree was clean
- Image: `sha256:42c98c4cf0f1efabd84dd15949d0197739e33dfb26312d29fcd3fcbb5f0bc741`

| Container | CPUs | Memory MB |
|---|---:|---:|
| `db` | 1 | 1024 |
| `gateway` | 0.2 | 64 |
| `keycloak` | 1 | 1024 |
| `monolith` | 2.8 | 1984 |

| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 521 | 0 | 8.8 | 19 | 39 | 57 | 13% / 43% |
| 25 | 1134 | 0 | 19.3 | 26 | 90 | 600 | 55% / 100% |
| 50 | 2434 | 0 | 41.2 | 29 | 120 | 300 | 34% / 50% |
| 100 | 4723 | 0 | 79.2 | 37 | 250 | 1500 | 42% / 55% |
| 200 | 4722 | 0 | 78.8 | 590 | 5500 | 7600 | 65% / 100% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-db-1` | 4% | 11% | 83 |
| 10 | `hms-gateway-1` | 1% | 2% | 10 |
| 10 | `hms-keycloak-1` | 2% | 21% | 462 |
| 10 | `hms-monolith-1` | 14% | 22% | 350 |
| 25 | `hms-db-1` | 11% | 25% | 96 |
| 25 | `hms-gateway-1` | 2% | 3% | 10 |
| 25 | `hms-keycloak-1` | 5% | 44% | 463 |
| 25 | `hms-monolith-1` | 38% | 66% | 340 |
| 50 | `hms-db-1` | 18% | 32% | 116 |
| 50 | `hms-gateway-1` | 4% | 6% | 10 |
| 50 | `hms-keycloak-1` | 3% | 17% | 474 |
| 50 | `hms-monolith-1` | 76% | 120% | 346 |
| 100 | `hms-db-1` | 35% | 98% | 188 |
| 100 | `hms-gateway-1` | 7% | 8% | 12 |
| 100 | `hms-keycloak-1` | 2% | 10% | 475 |
| 100 | `hms-monolith-1` | 138% | 175% | 360 |
| 200 | `hms-db-1` | 55% | 88% | 213 |
| 200 | `hms-gateway-1` | 6% | 9% | 16 |
| 200 | `hms-keycloak-1` | 3% | 13% | 475 |
| 200 | `hms-monolith-1` | 167% | 238% | 399 |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}/fhir` | 357 | 0 | 910 | 7100 |
| `POST /appointments` | 376 | 0 | 840 | 6200 |
| `POST /patients` | 370 | 0 | 790 | 5900 |
| `POST /admissions/{id}/discharge` | 224 | 0 | 1000 | 5800 |
| `POST /beds/{id}/status` | 212 | 0 | 710 | 5800 |
| `GET /patients/{id}` | 882 | 0 | 890 | 5700 |
| `POST /admissions` | 230 | 0 | 980 | 5700 |
| `GET /billing/accounts` | 330 | 0 | 140 | 5300 |
| `POST /billing/accounts/{id}/payments` | 113 | 0 | 830 | 5000 |
| `GET /patients?q=` | 1162 | 0 | 100 | 4500 |
| `GET /wards` | 466 | 0 | 98 | 4300 |
