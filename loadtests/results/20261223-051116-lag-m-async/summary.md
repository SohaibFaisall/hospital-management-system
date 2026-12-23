# Load test: m-async, delay run

- Started: 2026-12-23T05:11:16  ·  commit `23c462e`  ·  180 s per step, after a 20 s warm-up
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
| 10 | 1556 | 0 | 8.7 | 15 | 33 | 49 | 18% / 38% |
| 50 | 7996 | 0 | 44.6 | 12 | 36 | 77 | 28% / 62% |
| 100 | 15412 | 0 | 85.8 | 21 | 130 | 310 | 50% / 98% |
| 200 | 19604 | 0 | 109.1 | 610 | 1600 | 2100 | 64% / 92% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-audit-worker-1` | 4% | 7% | 71 |
| 10 | `hms-db-1` | 8% | 21% | 110 |
| 10 | `hms-gateway-1` | 1% | 2% | 12 |
| 10 | `hms-keycloak-1` | 2% | 33% | 416 |
| 10 | `hms-monolith-async-1` | 22% | 35% | 369 |
| 10 | `hms-rabbitmq-1` | 3% | 9% | 126 |
| 50 | `hms-audit-worker-1` | 14% | 23% | 72 |
| 50 | `hms-db-1` | 17% | 40% | 152 |
| 50 | `hms-gateway-1` | 3% | 4% | 14 |
| 50 | `hms-keycloak-1` | 2% | 19% | 423 |
| 50 | `hms-monolith-async-1` | 56% | 86% | 378 |
| 50 | `hms-rabbitmq-1` | 7% | 14% | 135 |
| 100 | `hms-audit-worker-1` | 28% | 32% | 72 |
| 100 | `hms-db-1` | 38% | 104% | 184 |
| 100 | `hms-gateway-1` | 7% | 9% | 16 |
| 100 | `hms-keycloak-1` | 3% | 63% | 417 |
| 100 | `hms-monolith-async-1` | 135% | 224% | 390 |
| 100 | `hms-rabbitmq-1` | 12% | 26% | 135 |
| 200 | `hms-audit-worker-1` | 11% | 31% | 72 |
| 200 | `hms-db-1` | 98% | 107% | 257 |
| 200 | `hms-gateway-1` | 6% | 8% | 19 |
| 200 | `hms-keycloak-1` | 4% | 100% | 444 |
| 200 | `hms-monolith-async-1` | 213% | 233% | 438 |
| 200 | `hms-rabbitmq-1` | 10% | 21% | 134 |

## Audit lag (`recorded_at - occurred_at`, every entry of the step, nearest-rank)

| Staff | Entries | Missing | Percentiles | p50 s | p95 s | max s | Drain s |
|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 1359 | 0 | yes | 0.041 | 0.068 | 0.143 | 0.0 |
| 50 | 5690 | 0 | yes | 0.044 | 0.085 | 0.308 | 0.1 |
| 100 | 10457 | 0 | yes | 21.097 | 24.847 | 25.504 | 21.7 |
| 200 | 12810 | 0 | yes | 147.342 | 156.203 | 156.770 | 156.7 |

Drain: from the step's end until every event of the step had its audit entry (and, in the microservices, Billing had handled every admission event), at 0.5 s resolution. The next step starts only after it. Entries of events after the step's end (requests still running then) are waited for but are not in the percentiles. In M-sync the entry is written in the request.

## Invoice lag (discharge response to invoice, timed on the host)

| Staff | Slots | Discharges | OK | Failed | Timed out | Percentiles | p50 s | p95 s | max s | Probe req/s |
|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 89 | 89 | 89 | 0 | 0 | yes | 0.026 | 0.042 | 0.701 | 2.01 |
| 50 | 89 | 89 | 89 | 0 | 0 | yes | 0.036 | 0.071 | 0.909 | 2.02 |
| 100 | 89 | 89 | 89 | 0 | 0 | yes | 0.049 | 0.204 | 1.376 | 2.02 |
| 200 | 89 | 47 | 47 | 0 | 0 | **incomplete** | 0.846 | 1.320 | 2.975 | 1.06 |

One probe patient is admitted and discharged on a fixed schedule, one slot every 2 s while Locust sends traffic, whether or not earlier invoices have arrived. A slot passed over because the system was still busy with the one before has no discharge, and marks the step incomplete, as do failures and timeouts (after 30 s), which are not in the percentiles. One query every 0.1 s follows all pending invoices, so a value is high by up to one interval and one request. The probe's requests are load on top of the simulated staff and are not in Locust's numbers; its events are among the audit entries. It queries only while an invoice is pending, so a version whose invoices take longer receives more of them: the column above is each step's measured rate. Invoices still pending when the traffic ends are waited for, under less load.

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions/{id}/discharge` | 903 | 0 | 1700 | 2400 |
| `POST /admissions` | 913 | 0 | 1500 | 2200 |
| `POST /billing/accounts/{id}/payments` | 486 | 0 | 990 | 1600 |
| `POST /appointments` | 1442 | 0 | 800 | 1400 |
| `GET /billing/accounts` | 1404 | 0 | 750 | 1300 |
| `POST /beds/{id}/status` | 901 | 0 | 620 | 1200 |
| `GET /patients/{id}/fhir` | 1427 | 0 | 540 | 1100 |
| `POST /patients` | 1383 | 0 | 620 | 1100 |
| `GET /patients/{id}` | 3879 | 0 | 560 | 1000 |
| `GET /wards` | 1970 | 0 | 500 | 990 |
| `GET /patients?q=` | 4896 | 0 | 460 | 980 |
