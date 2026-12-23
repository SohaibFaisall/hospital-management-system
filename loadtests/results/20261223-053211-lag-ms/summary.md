# Load test: ms, delay run

- Started: 2026-12-23T05:32:11  ·  commit `b33b96d`  ·  180 s per step, after a 20 s warm-up
- Machine: Intel64 Family 6 Model 142 Stepping 12, GenuineIntel, 8 logical cores, 15.7 GB RAM, Windows 11
- Load generator, API, PostgreSQL and Keycloak all on this one machine
- Version: `ms`
- Commit `b33b96d`; the working tree was clean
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
| 10 | 1611 | 0 | 9.0 | 14 | 33 | 73 | 19% / 50% |
| 50 | 7883 | 0 | 43.9 | 14 | 57 | 210 | 31% / 78% |
| 100 | 11975 | 0 | 66.6 | 380 | 830 | 1000 | 49% / 94% |
| 200 | 12217 | 401 | 68.0 | 2400 | 3000 | 3900 | 51% / 100% |

## Containers (docker stats, CPU as % of one core)

| Staff | Container | CPU mean | CPU max | Memory max MB |
|---:|---|---:|---:|---:|
| 10 | `hms-admissions-1` | 10% | 33% | 81 |
| 10 | `hms-audit-1` | 5% | 7% | 75 |
| 10 | `hms-billing-1` | 8% | 15% | 80 |
| 10 | `hms-billing-worker-1` | 2% | 6% | 70 |
| 10 | `hms-db-1` | 13% | 19% | 148 |
| 10 | `hms-keycloak-1` | 2% | 19% | 402 |
| 10 | `hms-ms-audit-worker-1` | 4% | 8% | 71 |
| 10 | `hms-ms-gateway-1` | 1% | 3% | 10 |
| 10 | `hms-patients-1` | 12% | 19% | 96 |
| 10 | `hms-rabbitmq-1` | 4% | 9% | 116 |
| 10 | `hms-scheduling-1` | 6% | 10% | 84 |
| 50 | `hms-admissions-1` | 18% | 59% | 82 |
| 50 | `hms-audit-1` | 4% | 6% | 75 |
| 50 | `hms-billing-1` | 13% | 32% | 83 |
| 50 | `hms-billing-worker-1` | 6% | 18% | 71 |
| 50 | `hms-db-1` | 20% | 38% | 171 |
| 50 | `hms-keycloak-1` | 2% | 38% | 404 |
| 50 | `hms-ms-audit-worker-1` | 14% | 28% | 71 |
| 50 | `hms-ms-gateway-1` | 3% | 4% | 11 |
| 50 | `hms-patients-1` | 27% | 40% | 110 |
| 50 | `hms-rabbitmq-1` | 8% | 17% | 117 |
| 50 | `hms-scheduling-1` | 8% | 16% | 86 |
| 100 | `hms-admissions-1` | 33% | 62% | 85 |
| 100 | `hms-audit-1` | 4% | 5% | 76 |
| 100 | `hms-billing-1` | 20% | 32% | 85 |
| 100 | `hms-billing-worker-1` | 10% | 19% | 71 |
| 100 | `hms-db-1` | 52% | 74% | 190 |
| 100 | `hms-keycloak-1` | 2% | 44% | 403 |
| 100 | `hms-ms-audit-worker-1` | 26% | 31% | 72 |
| 100 | `hms-ms-gateway-1` | 4% | 6% | 13 |
| 100 | `hms-patients-1` | 67% | 74% | 117 |
| 100 | `hms-rabbitmq-1` | 12% | 22% | 118 |
| 100 | `hms-scheduling-1` | 13% | 20% | 86 |
| 200 | `hms-admissions-1` | 29% | 57% | 87 |
| 200 | `hms-audit-1` | 4% | 7% | 76 |
| 200 | `hms-billing-1` | 21% | 31% | 86 |
| 200 | `hms-billing-worker-1` | 8% | 14% | 71 |
| 200 | `hms-db-1` | 48% | 85% | 200 |
| 200 | `hms-keycloak-1` | 3% | 81% | 432 |
| 200 | `hms-ms-audit-worker-1` | 25% | 32% | 71 |
| 200 | `hms-ms-gateway-1` | 4% | 5% | 16 |
| 200 | `hms-patients-1` | 68% | 73% | 119 |
| 200 | `hms-rabbitmq-1` | 12% | 21% | 117 |
| 200 | `hms-scheduling-1` | 13% | 20% | 88 |

## Audit lag (`recorded_at - occurred_at`, every entry of the step, nearest-rank)

| Staff | Entries | Missing | Percentiles | p50 s | p95 s | max s | Drain s |
|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 1435 | 0 | yes | 0.038 | 0.062 | 0.171 | 0.0 |
| 50 | 5598 | 0 | yes | 0.040 | 0.095 | 0.304 | 0.1 |
| 100 | 8271 | 0 | yes | 0.185 | 0.454 | 0.840 | 0.1 |
| 200 | 7825 | 0 | yes | 0.210 | 0.472 | 0.961 | 0.7 |

Drain: from the step's end until every event of the step had its audit entry (and, in the microservices, Billing had handled every admission event), at 0.5 s resolution. The next step starts only after it. Entries of events after the step's end (requests still running then) are waited for but are not in the percentiles. In M-sync the entry is written in the request.

## Invoice lag (discharge response to invoice, timed on the host)

| Staff | Slots | Discharges | OK | Failed | Timed out | Percentiles | p50 s | p95 s | max s | Probe req/s |
|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|
| 10 | 89 | 89 | 89 | 0 | 0 | yes | 0.143 | 0.167 | 0.680 | 2.5 |
| 50 | 89 | 89 | 89 | 0 | 0 | yes | 0.168 | 0.394 | 1.021 | 2.48 |
| 100 | 89 | 89 | 89 | 0 | 0 | yes | 0.264 | 0.777 | 1.400 | 2.46 |
| 200 | 89 | 68 | 68 | 21 | 0 | **incomplete** | 0.295 | 0.962 | 1.574 | 2.21 |

One probe patient is admitted and discharged on a fixed schedule, one slot every 2 s while Locust sends traffic, whether or not earlier invoices have arrived. A slot passed over because the system was still busy with the one before has no discharge, and marks the step incomplete, as do failures and timeouts (after 30 s), which are not in the percentiles. One query every 0.1 s follows all pending invoices, so a value is high by up to one interval and one request. The probe's requests are load on top of the simulated staff and are not in Locust's numbers; its events are among the audit entries. It queries only while an invoice is pending, so a version whose invoices take longer receives more of them: the column above is each step's measured rate. Invoices still pending when the traffic ends are waited for, under less load.

## Endpoints at 200 staff (slowest p95 first)

| Endpoint | Requests | Failures | p50 ms | p95 ms |
|---|---:|---:|---:|---:|
| `GET /patients/{id}` | 2535 | 0 | 2600 | 3200 |
| `GET /patients?q=` | 3012 | 0 | 2600 | 3200 |
| `GET /patients/{id}/fhir` | 947 | 0 | 2600 | 3100 |
| `POST /patients` | 889 | 0 | 2600 | 3100 |
| `POST /admissions` | 629 | 160 | 650 | 2000 |
| `POST /appointments` | 890 | 241 | 650 | 2000 |
| `POST /billing/accounts/{id}/payments` | 302 | 0 | 100 | 850 |
| `GET /billing/accounts` | 881 | 0 | 74 | 660 |
| `POST /admissions/{id}/discharge` | 468 | 0 | 30 | 170 |
| `GET /wards` | 1196 | 0 | 15 | 140 |
| `POST /beds/{id}/status` | 468 | 0 | 18 | 110 |
