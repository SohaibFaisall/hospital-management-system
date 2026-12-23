# Load test: m-async, delay run

- Started: 2026-12-23T04:51:57  ·  commit `23c462e`  ·  180 s per step, after a 20 s warm-up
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
| 10 | 1577 | 0 | 8.8 | 15 | 33 | 47 | 15% / 29% |
| 50 | 7906 | 0 | 44.1 | 11 | 32 | 67 | 26% / 61% |
| 100 | 15211 | 0 | 84.7 | 19 | 110 | 390 | 46% / 84% |
| 200 | 18554 | 0 | 103.2 | 700 | 1800 | 2500 | 66% / 100% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-audit-worker-1` | 3% | 8% | 71 |
| 10 | `hms-db-1` | 8% | 17% | 108 |
| 10 | `hms-gateway-1` | 1% | 3% | 12 |
| 10 | `hms-keycloak-1` | 2% | 18% | 410 |
| 10 | `hms-monolith-async-1` | 22% | 47% | 368 |
| 10 | `hms-rabbitmq-1` | 3% | 9% | 125 |
| 50 | `hms-audit-worker-1` | 13% | 23% | 70 |
| 50 | `hms-db-1` | 15% | 28% | 143 |
| 50 | `hms-gateway-1` | 3% | 4% | 11 |
| 50 | `hms-keycloak-1` | 2% | 32% | 409 |
| 50 | `hms-monolith-async-1` | 51% | 80% | 350 |
| 50 | `hms-rabbitmq-1` | 7% | 14% | 104 |
| 100 | `hms-audit-worker-1` | 28% | 32% | 70 |
| 100 | `hms-db-1` | 35% | 99% | 187 |
| 100 | `hms-gateway-1` | 6% | 9% | 12 |
| 100 | `hms-keycloak-1` | 4% | 93% | 403 |
| 100 | `hms-monolith-async-1` | 124% | 236% | 360 |
| 100 | `hms-rabbitmq-1` | 12% | 28% | 105 |
| 200 | `hms-audit-worker-1` | 14% | 31% | 70 |
| 200 | `hms-db-1` | 99% | 116% | 264 |
| 200 | `hms-gateway-1` | 6% | 8% | 16 |
| 200 | `hms-keycloak-1` | 4% | 94% | 421 |
| 200 | `hms-monolith-async-1` | 213% | 243% | 410 |
| 200 | `hms-rabbitmq-1` | 10% | 22% | 105 |

## Audit lag (`recorded_at - occurred_at`, every entry of the step, nearest-rank)

| Staff | Entries | Missing | Percentiles | p50 s | p95 s | max s | Drain s |
|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 1387 | 0 | yes | 0.040 | 0.066 | 0.099 | 0.0 |
| 50 | 5619 | 0 | yes | 0.043 | 0.082 | 0.251 | 0.0 |
| 100 | 10183 | 0 | yes | 9.862 | 13.246 | 13.711 | 7.2 |
| 200 | 12428 | 0 | yes | 128.968 | 140.859 | 141.685 | 140.7 |

Drain: from the step's end until every event of the step had its audit entry (and, in the microservices, Billing had handled every admission event), at 0.5 s resolution. The next step starts only after it. Entries of events after the step's end (requests still running then) are waited for but are not in the percentiles. In M-sync the entry is written in the request.

## Invoice lag (discharge response to invoice, timed on the host)

| Staff | Slots | Discharges | OK | Failed | Timed out | Percentiles | p50 s | p95 s | max s | Probe req/s |
|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 89 | 89 | 89 | 0 | 0 | yes | 0.023 | 0.033 | 0.859 | 2.01 |
| 50 | 89 | 89 | 89 | 0 | 0 | yes | 0.034 | 0.054 | 0.902 | 2.01 |
| 100 | 87 | 87 | 87 | 0 | 0 | yes | 0.051 | 0.181 | 1.506 | 2.0 |
| 200 | 89 | 43 | 43 | 0 | 0 | **incomplete** | 0.839 | 1.830 | 2.425 | 0.97 |

One probe patient is admitted and discharged on a fixed schedule, one slot every 2 s while Locust sends traffic, whether or not earlier invoices have arrived. A slot passed over because the system was still busy with the one before has no discharge, and marks the step incomplete, as do failures and timeouts (after 30 s), which are not in the percentiles. One query every 0.1 s follows all pending invoices, so a value is high by up to one interval and one request. The probe's requests are load on top of the simulated staff and are not in Locust's numbers; its events are among the audit entries. It queries only while an invoice is pending, so a version whose invoices take longer receives more of them: the column above is each step's measured rate. Invoices still pending when the traffic ends are waited for, under less load.

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions/{id}/discharge` | 924 | 0 | 1800 | 2700 |
| `POST /admissions` | 933 | 0 | 1600 | 2600 |
| `POST /billing/accounts/{id}/payments` | 427 | 0 | 1100 | 1800 |
| `POST /appointments` | 1339 | 0 | 880 | 1600 |
| `GET /billing/accounts` | 1296 | 0 | 820 | 1500 |
| `GET /patients/{id}` | 3696 | 0 | 630 | 1300 |
| `POST /beds/{id}/status` | 917 | 0 | 680 | 1300 |
| `POST /patients` | 1336 | 0 | 670 | 1300 |
| `GET /patients/{id}/fhir` | 1392 | 0 | 610 | 1200 |
| `GET /wards` | 1796 | 0 | 570 | 1200 |
| `GET /patients?q=` | 4498 | 0 | 530 | 1100 |
