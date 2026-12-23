# Update order

Written by `loadtests/update_order.py --summary`.

## `1-ms` (feature 1, ms)

| After | Requests as expected | Dead letters | Not audited | Problems |
|---|---:|---:|---:|---|
| start: everything old | 4 of 4 | 0 | 0 | (contact ignored) |
| migrate patients | 4 of 4 | 0 | 0 | (contact ignored) |
| update patients | 4 of 4 | 0 | 0 | (contact returned) |

## `2-ms-workers-first` (feature 2, ms)

| After | Requests as expected | Dead letters | Not audited | Problems |
|---|---:|---:|---:|---|
| start: everything old | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| migrate billing | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| migrate admissions | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update billing-worker | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update ms-audit-worker | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update admissions | 10 of 10 | 0 | 0 | (emergency flag stored) |

## `2-ms-admissions-first` (feature 2, ms)

| After | Requests as expected | Dead letters | Not audited | Problems |
|---|---:|---:|---:|---|
| start: everything old | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| migrate billing | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| migrate admissions | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update admissions | 10 of 10 | 6 | 2 | 2 dead letters in audit.all.dead; 4 dead letters in billing.admissions.dead; 2 events without an audit entry; normal stay has no invoice; emergency stay has no invoice; (emergency flag stored) |
| update billing-worker | 10 of 10 | 2 | 2 | 2 dead letters in audit.all.dead; 2 events without an audit entry; (emergency flag stored) |
| update ms-audit-worker | 10 of 10 | 0 | 0 | (emergency flag stored) |

## `2-ms-tariff-last` (feature 2, ms)

| After | Requests as expected | Dead letters | Not audited | Problems |
|---|---:|---:|---:|---|
| start: everything old | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| migrate admissions | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update billing-worker | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update ms-audit-worker | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update admissions | 10 of 10 | 2 | 0 | 2 dead letters in billing.admissions.dead; emergency stay has no invoice; (emergency flag stored) |
| migrate billing | 10 of 10 | 0 | 0 | (emergency flag stored) |

## `2-m-async-worker-first` (feature 2, m-async)

| After | Requests as expected | Dead letters | Not audited | Problems |
|---|---:|---:|---:|---|
| start: everything old | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| migrate monolith-async | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update audit-worker | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update monolith-async | 10 of 10 | 0 | 0 | (emergency flag stored) |

## `2-m-async-monolith-first` (feature 2, m-async)

| After | Requests as expected | Dead letters | Not audited | Problems |
|---|---:|---:|---:|---|
| start: everything old | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| migrate monolith-async | 10 of 10 | 0 | 0 | (emergency flag ignored) |
| update monolith-async | 10 of 10 | 2 | 2 | 2 dead letters in audit.all.dead; 2 events without an audit entry; (emergency flag stored) |
| update audit-worker | 10 of 10 | 0 | 0 | (emergency flag stored) |

## `3-ms-admissions-first` (feature 3, ms)

| After | Requests as expected | Dead letters | Not audited | Problems |
|---|---:|---:|---:|---|
| start: everything old | 3 of 3 | 0 | 0 | - |
| update admissions | 3 of 3 | 0 | 0 | - |
| update scheduling | 3 of 3 | 0 | 0 | - |
| stop admissions | 1 of 3 | 0 | 0 | book answered 503 instead of 201; book a patient in hospital answered 503 instead of 409 |

## `3-ms-scheduling-first` (feature 3, ms)

| After | Requests as expected | Dead letters | Not audited | Problems |
|---|---:|---:|---:|---|
| start: everything old | 3 of 3 | 0 | 0 | - |
| update scheduling | 1 of 3 | 0 | 0 | book answered 503 instead of 201; book a patient in hospital answered 503 instead of 409 |
| update admissions | 3 of 3 | 0 | 0 | - |
