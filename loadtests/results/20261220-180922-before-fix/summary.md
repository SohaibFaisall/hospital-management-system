# Load test: BEFORE fix (be926c2): uvicorn 4 workers, PostgreSQL 17, Keycloak

- Started: 2026-12-20T18:09:22  ·  commit `be926c2`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine

| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 473 | 0 | 8.0 | 22 | 70 | 300 | 25% / 52% |
| 25 | 1155 | 0 | 19.6 | 27 | 97 | 800 | 38% / 68% |
| 50 | 2421 | 0 | 41.0 | 25 | 94 | 480 | 42% / 79% |
| 100 | 4712 | 0 | 79.1 | 32 | 270 | 770 | 55% / 100% |
| 200 | 356 | 79 | 9.8 | 30000 | 31000 | 31695 | 21% / 67% |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}` | 66 | 16 | 31000 | 31695 |
| `POST /admissions` | 14 | 4 | 31000 | 31658 |
| `POST /patients` | 32 | 7 | 31000 | 31570 |
| `GET /patients/{id}/fhir` | 35 | 12 | 31000 | 31000 |
| `POST /appointments` | 23 | 7 | 31000 | 31000 |
| `POST /billing/accounts/{id}/payments` | 5 | 1 | 1700 | 31000 |
| `GET /billing/accounts` | 32 | 8 | 580 | 30877 |
| `GET /patients?q=` | 105 | 16 | 400 | 30862 |
| `GET /wards` | 35 | 8 | 550 | 30817 |
| `POST /admissions/{id}/discharge` | 9 | 0 | 1100 | 1499 |
