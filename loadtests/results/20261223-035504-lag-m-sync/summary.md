# Load test: m-sync, delay run

- Started: 2026-12-23T03:55:04  ·  commit `23c462e`  ·  180 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine
- Version: `m-sync`
- Commit `23c462e`; the working tree was clean
- Image: `sha256:42c98c4cf0f1efabd84dd15949d0197739e33dfb26312d29fcd3fcbb5f0bc741`

| Container | CPUs | Memory MB |
|---|---:|---:|
| `db` | 1 | 1024 |
| `gateway` | 0.2 | 64 |
| `keycloak` | 1 | 1024 |
| `monolith` | 2.8 | 1984 |

| Staff | Requests | Failures | Req/s | p50 ms | p95 ms | p99 ms | Host CPU mean / max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 1582 | 0 | 8.8 | 20 | 41 | 57 | 15% / 46% |
| 50 | 7935 | 0 | 44.2 | 14 | 38 | 65 | 21% / 42% |
| 100 | 15475 | 0 | 86.1 | 21 | 130 | 480 | 36% / 92% |
| 200 | 18003 | 0 | 100.2 | 710 | 2200 | 3100 | 56% / 99% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-db-1` | 5% | 17% | 92 |
| 10 | `hms-gateway-1` | 1% | 2% | 13 |
| 10 | `hms-keycloak-1` | 2% | 15% | 416 |
| 10 | `hms-monolith-1` | 18% | 30% | 362 |
| 50 | `hms-db-1` | 11% | 28% | 135 |
| 50 | `hms-gateway-1` | 3% | 4% | 11 |
| 50 | `hms-keycloak-1` | 2% | 12% | 411 |
| 50 | `hms-monolith-1` | 49% | 76% | 346 |
| 100 | `hms-db-1` | 27% | 98% | 202 |
| 100 | `hms-gateway-1` | 6% | 8% | 13 |
| 100 | `hms-keycloak-1` | 2% | 20% | 412 |
| 100 | `hms-monolith-1` | 109% | 190% | 360 |
| 200 | `hms-db-1` | 60% | 104% | 257 |
| 200 | `hms-gateway-1` | 7% | 8% | 17 |
| 200 | `hms-keycloak-1` | 5% | 101% | 446 |
| 200 | `hms-monolith-1` | 183% | 220% | 401 |

## Audit lag (`recorded_at - occurred_at`, every entry of the step, nearest-rank)

| Staff | Entries | Missing | Percentiles | p50 s | p95 s | max s | Drain s |
|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 1419 | 0 | yes | 0.004 | 0.010 | 0.024 | 0.0 |
| 50 | 5672 | 0 | yes | 0.003 | 0.014 | 0.305 | 0.0 |
| 100 | 10586 | 0 | yes | 0.007 | 0.122 | 1.679 | 0.0 |
| 200 | 12035 | 0 | yes | 0.564 | 0.923 | 1.791 | 0.0 |

Drain: from the step's end until every event of the step had its audit entry (and, in the microservices, Billing had handled every admission event), at 0.5 s resolution. The next step starts only after it. Entries of events after the step's end (requests still running then) are waited for but are not in the percentiles. In M-sync the entry is written in the request.

## Invoice lag (discharge response to invoice, timed on the host)

| Staff | Slots | Discharges | OK | Failed | Timed out | Percentiles | p50 s | p95 s | max s | Probe req/s |
|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 89 | 89 | 89 | 0 | 0 | yes | 0.023 | 0.038 | 0.685 | 2.01 |
| 50 | 89 | 89 | 89 | 0 | 0 | yes | 0.031 | 0.049 | 0.808 | 2.01 |
| 100 | 89 | 89 | 89 | 0 | 0 | yes | 0.042 | 0.078 | 1.260 | 2.01 |
| 200 | 89 | 52 | 52 | 0 | 0 | **incomplete** | 0.246 | 1.913 | 2.531 | 1.17 |

One probe patient is admitted and discharged on a fixed schedule, one slot every 2 s while Locust sends traffic, whether or not earlier invoices have arrived. A slot passed over because the system was still busy with the one before has no discharge, and marks the step incomplete, as do failures and timeouts (after 30 s), which are not in the percentiles. One query every 0.1 s follows all pending invoices, so a value is high by up to one interval and one request. The probe's requests are load on top of the simulated staff and are not in Locust's numbers; its events are among the audit entries. It queries only while an invoice is pending, so a version whose invoices take longer receives more of them: the column above is each step's measured rate. Invoices still pending when the traffic ends are waited for, under less load.

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `POST /admissions` | 861 | 0 | 910 | 2400 |
| `POST /admissions/{id}/discharge` | 856 | 0 | 1000 | 2400 |
| `POST /appointments` | 1315 | 0 | 880 | 2400 |
| `GET /patients/{id}` | 3559 | 0 | 860 | 2300 |
| `GET /patients/{id}/fhir` | 1295 | 0 | 890 | 2300 |
| `POST /beds/{id}/status` | 853 | 0 | 870 | 2300 |
| `POST /patients` | 1370 | 0 | 870 | 2300 |
| `POST /billing/accounts/{id}/payments` | 472 | 0 | 810 | 2100 |
| `GET /wards` | 1775 | 0 | 110 | 1900 |
| `GET /billing/accounts` | 1355 | 0 | 120 | 1700 |
| `GET /patients?q=` | 4292 | 0 | 98 | 1700 |
