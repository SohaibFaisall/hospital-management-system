# Load test: m-async, delay run

- Started: 2026-12-23T04:32:59  ·  commit `23c462e`  ·  180 s per step, after a 20 s warm-up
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
| 10 | 1580 | 0 | 8.8 | 13 | 31 | 44 | 20% / 58% |
| 50 | 7848 | 0 | 43.8 | 11 | 32 | 61 | 25% / 79% |
| 100 | 15637 | 0 | 87.1 | 18 | 78 | 240 | 45% / 76% |
| 200 | 20398 | 0 | 113.5 | 530 | 1500 | 2100 | 61% / 80% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-audit-worker-1` | 4% | 7% | 69 |
| 10 | `hms-db-1` | 7% | 16% | 106 |
| 10 | `hms-gateway-1` | 1% | 4% | 9 |
| 10 | `hms-keycloak-1` | 2% | 23% | 403 |
| 10 | `hms-monolith-async-1` | 20% | 51% | 340 |
| 10 | `hms-rabbitmq-1` | 3% | 8% | 103 |
| 50 | `hms-audit-worker-1` | 12% | 23% | 70 |
| 50 | `hms-db-1` | 15% | 34% | 140 |
| 50 | `hms-gateway-1` | 3% | 5% | 11 |
| 50 | `hms-keycloak-1` | 2% | 9% | 410 |
| 50 | `hms-monolith-async-1` | 51% | 97% | 347 |
| 50 | `hms-rabbitmq-1` | 7% | 15% | 104 |
| 100 | `hms-audit-worker-1` | 29% | 31% | 70 |
| 100 | `hms-db-1` | 34% | 88% | 176 |
| 100 | `hms-gateway-1` | 6% | 8% | 12 |
| 100 | `hms-keycloak-1` | 2% | 27% | 411 |
| 100 | `hms-monolith-async-1` | 122% | 205% | 359 |
| 100 | `hms-rabbitmq-1` | 12% | 21% | 105 |
| 200 | `hms-audit-worker-1` | 14% | 32% | 70 |
| 200 | `hms-db-1` | 98% | 108% | 249 |
| 200 | `hms-gateway-1` | 6% | 8% | 16 |
| 200 | `hms-keycloak-1` | 4% | 101% | 440 |
| 200 | `hms-monolith-async-1` | 210% | 231% | 409 |
| 200 | `hms-rabbitmq-1` | 11% | 23% | 105 |

## Audit lag (`recorded_at - occurred_at`, every entry of the step, nearest-rank)

| Staff | Entries | Missing | Percentiles | p50 s | p95 s | max s | Drain s |
|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 1402 | 0 | yes | 0.041 | 0.066 | 0.135 | 0.0 |
| 50 | 5394 | 0 | yes | 0.043 | 0.079 | 0.448 | 0.0 |
| 100 | 10606 | 0 | yes | 1.686 | 7.256 | 7.653 | 7.2 |
| 200 | 13302 | 0 | yes | 121.871 | 133.458 | 134.940 | 134.7 |

Drain: from the step's end until every event of the step had its audit entry (and, in the microservices, Billing had handled every admission event), at 0.5 s resolution. The next step starts only after it. Entries of events after the step's end (requests still running then) are waited for but are not in the percentiles. In M-sync the entry is written in the request.

## Invoice lag (discharge response to invoice, timed on the host)

| Staff | Slots | Discharges | OK | Failed | Timed out | Percentiles | p50 s | p95 s | max s | Probe req/s |
|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 89 | 89 | 89 | 0 | 0 | yes | 0.026 | 0.038 | 0.861 | 2.01 |
| 50 | 89 | 89 | 89 | 0 | 0 | yes | 0.035 | 0.066 | 1.029 | 2.02 |
| 100 | 89 | 89 | 89 | 0 | 0 | yes | 0.049 | 0.130 | 1.670 | 2.01 |
| 200 | 89 | 49 | 49 | 0 | 0 | **incomplete** | 0.615 | 1.205 | 2.276 | 1.1 |

One probe patient is admitted and discharged on a fixed schedule, one slot every 2 s while Locust sends traffic, whether or not earlier invoices have arrived. A slot passed over because the system was still busy with the one before has no discharge, and marks the step incomplete, as do failures and timeouts (after 30 s), which are not in the percentiles. One query every 0.1 s follows all pending invoices, so a value is high by up to one interval and one request. The probe's requests are load on top of the simulated staff and are not in Locust's numbers; its events are among the audit entries. It queries only while an invoice is pending, so a version whose invoices take longer receives more of them: the column above is each step's measured rate. Invoices still pending when the traffic ends are waited for, under less load.

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions/{id}/discharge` | 920 | 0 | 1600 | 2300 |
| `POST /admissions` | 930 | 0 | 1400 | 2100 |
| `POST /billing/accounts/{id}/payments` | 502 | 0 | 890 | 1500 |
| `GET /billing/accounts` | 1472 | 0 | 620 | 1200 |
| `POST /appointments` | 1462 | 0 | 720 | 1200 |
| `POST /beds/{id}/status` | 918 | 0 | 530 | 1000 |
| `POST /patients` | 1499 | 0 | 530 | 1000 |
| `GET /patients/{id}` | 4018 | 0 | 480 | 960 |
| `GET /patients/{id}/fhir` | 1546 | 0 | 460 | 930 |
| `GET /wards` | 1995 | 0 | 430 | 880 |
| `GET /patients?q=` | 5136 | 0 | 390 | 870 |
