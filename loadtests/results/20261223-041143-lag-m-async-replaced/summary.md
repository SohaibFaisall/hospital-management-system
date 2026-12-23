# Load test: m-async, delay run

- Started: 2026-12-23T04:11:43  ·  commit `23c462e`  ·  180 s per step, after a 20 s warm-up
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
| 10 | 1547 | 0 | 8.6 | 16 | 33 | 45 | 16% / 39% |
| 50 | 7629 | 0 | 42.5 | 23 | 220 | 440 | 62% / 100% |
| 100 | 15006 | 0 | 83.4 | 35 | 240 | 660 | 66% / 100% |
| 200 | 17876 | 0 | 99.5 | 750 | 2000 | 2800 | 69% / 100% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-audit-worker-1` | 4% | 7% | 71 |
| 10 | `hms-db-1` | 7% | 13% | 108 |
| 10 | `hms-gateway-1` | 1% | 2% | 12 |
| 10 | `hms-keycloak-1` | 2% | 35% | 417 |
| 10 | `hms-monolith-async-1` | 22% | 41% | 397 |
| 10 | `hms-rabbitmq-1` | 3% | 8% | 143 |
| 50 | `hms-audit-worker-1` | 20% | 31% | 71 |
| 50 | `hms-db-1` | 24% | 53% | 143 |
| 50 | `hms-gateway-1` | 4% | 6% | 13 |
| 50 | `hms-keycloak-1` | 3% | 23% | 424 |
| 50 | `hms-monolith-async-1` | 80% | 147% | 403 |
| 50 | `hms-rabbitmq-1` | 9% | 21% | 150 |
| 100 | `hms-audit-worker-1` | 27% | 32% | 70 |
| 100 | `hms-db-1` | 42% | 102% | 212 |
| 100 | `hms-gateway-1` | 7% | 9% | 13 |
| 100 | `hms-keycloak-1` | 3% | 20% | 405 |
| 100 | `hms-monolith-async-1` | 153% | 236% | 365 |
| 100 | `hms-rabbitmq-1` | 14% | 27% | 119 |
| 200 | `hms-audit-worker-1` | 12% | 32% | 70 |
| 200 | `hms-db-1` | 98% | 110% | 263 |
| 200 | `hms-gateway-1` | 6% | 8% | 16 |
| 200 | `hms-keycloak-1` | 6% | 100% | 409 |
| 200 | `hms-monolith-async-1` | 212% | 237% | 414 |
| 200 | `hms-rabbitmq-1` | 10% | 30% | 116 |

## Audit lag (`recorded_at - occurred_at`, every entry of the step, nearest-rank)

| Staff | Entries | Missing | Percentiles | p50 s | p95 s | max s | Drain s |
|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 1325 | 0 | yes | 0.041 | 0.067 | 0.110 | 0.0 |
| 50 | 5430 | 0 | yes | 0.171 | 13.349 | 14.110 | 0.1 |
| 100 | 10279 | 0 | yes | 28.159 | 47.679 | 48.121 | 43.2 |
| 200 | 11699 | 0 | yes | 135.189 | 137.532 | 138.774 | 135.9 |

Drain: from the step's end until every event of the step had its audit entry (and, in the microservices, Billing had handled every admission event), at 0.5 s resolution. The next step starts only after it. Entries of events after the step's end (requests still running then) are waited for but are not in the percentiles. In M-sync the entry is written in the request.

## Invoice lag (discharge response to invoice, timed on the host)

| Staff | Slots | Discharges | OK | Failed | Timed out | Percentiles | p50 s | p95 s | max s | Probe req/s |
|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 89 | 89 | 89 | 0 | 0 | yes | 0.025 | 0.037 | 0.704 | 2.01 |
| 50 | 89 | 89 | 89 | 0 | 0 | yes | 0.054 | 0.188 | 3.306 | 2.01 |
| 100 | 89 | 89 | 89 | 0 | 0 | yes | 0.077 | 0.323 | 0.916 | 2.01 |
| 200 | 89 | 41 | 41 | 0 | 0 | **incomplete** | 0.898 | 1.587 | 4.497 | 0.92 |

One probe patient is admitted and discharged on a fixed schedule, one slot every 2 s while Locust sends traffic, whether or not earlier invoices have arrived. A slot passed over because the system was still busy with the one before has no discharge, and marks the step incomplete, as do failures and timeouts (after 30 s), which are not in the percentiles. One query every 0.1 s follows all pending invoices, so a value is high by up to one interval and one request. The probe's requests are load on top of the simulated staff and are not in Locust's numbers; its events are among the audit entries. It queries only while an invoice is pending, so a version whose invoices take longer receives more of them: the column above is each step's measured rate. Invoices still pending when the traffic ends are waited for, under less load.

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions/{id}/discharge` | 833 | 0 | 2000 | 3400 |
| `POST /admissions` | 842 | 0 | 1700 | 2900 |
| `POST /billing/accounts/{id}/payments` | 432 | 0 | 1200 | 2100 |
| `GET /billing/accounts` | 1304 | 0 | 880 | 1700 |
| `POST /appointments` | 1266 | 0 | 970 | 1700 |
| `POST /patients` | 1314 | 0 | 740 | 1500 |
| `GET /patients/{id}` | 3473 | 0 | 690 | 1400 |
| `POST /beds/{id}/status` | 828 | 0 | 770 | 1400 |
| `GET /patients/{id}/fhir` | 1348 | 0 | 670 | 1300 |
| `GET /patients?q=` | 4475 | 0 | 600 | 1200 |
| `GET /wards` | 1761 | 0 | 620 | 1200 |
