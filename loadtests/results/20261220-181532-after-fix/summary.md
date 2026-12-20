# Load test: AFTER fix (commit in endpoint thread + 5 s audit lock limit): uvicorn 4 workers, PostgreSQL 17, Keycloak

- Started: 2026-12-20T18:15:32  ·  commit `be926c2`  ·  60 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine

| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 506 | 0 | 8.5 | 25 | 63 | 94 | 22% / 37% |
| 25 | 1253 | 0 | 21.0 | 26 | 83 | 150 | 33% / 65% |
| 50 | 2298 | 0 | 39.2 | 30 | 100 | 360 | 41% / 64% |
| 100 | 4441 | 0 | 75.3 | 40 | 320 | 1300 | 51% / 99% |
| 200 | 5733 | 0 | 97.3 | 870 | 1500 | 1700 | 53% / 81% |

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}` | 1067 | 0 | 1100 | 1600 |
| `POST /admissions` | 336 | 0 | 1100 | 1600 |
| `POST /admissions/{id}/discharge` | 329 | 0 | 1100 | 1600 |
| `POST /appointments` | 401 | 0 | 1100 | 1600 |
| `POST /beds/{id}/status` | 322 | 0 | 1100 | 1600 |
| `POST /patients` | 427 | 0 | 1100 | 1600 |
| `GET /patients/{id}/fhir` | 402 | 0 | 1100 | 1500 |
| `POST /billing/accounts/{id}/payments` | 141 | 0 | 1000 | 1500 |
| `GET /billing/accounts` | 389 | 0 | 230 | 730 |
| `GET /patients?q=` | 1392 | 0 | 210 | 690 |
| `GET /wards` | 527 | 0 | 190 | 680 |
