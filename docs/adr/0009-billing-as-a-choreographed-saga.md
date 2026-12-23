# ADR-0009: Billing as a choreographed saga over admission events

- **Status:** Accepted
- **Date:** 2026-12-20

## Context

An inpatient stay produces a bill: an admission fee, then a charge for every night,
priced by the type of ward. The stay changes over days (transfers between wards) and
can even turn out to be a mistake (admitted in error). Billing has to follow along
without Admissions knowing anything about money.

This is the module that matters most for the research comparison. In Phase 2,
Admissions and Billing become separate services, and the workflow becomes a
distributed **saga**. Phase 1 builds the same saga in-process, so the two versions
differ only in architecture.

## Decision

### 1. Choreography: Billing reacts to events, Admissions doesn't call Billing

```mermaid
sequenceDiagram
    actor D as Doctor
    participant A as Admissions
    participant Bus as Event bus
    participant Au as Audit
    participant B as Billing

    D->>A: admit
    A->>Bus: PatientAdmitted (ward_type)
    Bus->>Au: record
    Bus->>B: open account, charge admission fee
    D->>A: transfer
    A->>Bus: PatientTransferred (to_ward_type)
    Bus->>B: close stay segment, open next
    D->>A: discharge
    A->>Bus: PatientDischarged
    Bus->>Au: record
    Bus->>B: count bed days, issue invoice
    B->>Bus: InvoiceIssued
    Bus->>Au: record (after the discharge)
    Note over A,B: Admitted in error? AdmissionCancelled → Billing voids the account (compensation)
```

| Saga step | Event | Billing's action |
|---|---|---|
| Start | `PatientAdmitted` | Open account, start stay segment, charge admission fee |
| Progress | `PatientTransferred` | Split the segment at the time of the move, new ward type from then |
| Complete | `PatientDischarged` | Close segment, charge bed days, issue invoice (`InvoiceIssued`) |
| **Compensate** | `AdmissionCancelled` | Void the account, nothing owed (`BillingAccountVoided`) |
| Settle | payments via API | `PaymentRecorded`, then `InvoicePaid` at zero balance |

### 2. Event-carried state: Billing never reads Admissions' tables

The events carry `ward_type`, so Billing builds its **own** record of stay segments.
This is what lets Billing become a separate service later without new queries. One
test feeds Billing hand-made events for a stay that never existed in Admissions, and
gets a correct invoice.

### 3. Billing rules

- **Midnight census:** one bed day per midnight spent admitted, charged to the ward
  occupied at that midnight, in the **hospital's timezone** (`Europe/London`). A stay
  crossing no midnight is one day. This is how hospitals count occupied bed days.
- **Money is integer pence,** never floating point. The database checks
  `amount = quantity × unit price` and `0 ≤ paid ≤ total`.
- **Prices are copied onto each charge line,** so a later tariff change never alters
  an existing charge. The admission fee is priced at admission, bed days at discharge.
- **Cancellation only within 24 hours.** Later corrections are clinical events
  (discharge), not deletions of history.

### 4. Every consumer is idempotent

A message broker may deliver the same event twice. Billing records each processed
event ID (`billing_processed_events`) in the same transaction as its effects, so a
duplicate does nothing. Testing this exposed that **the audit log was not
idempotent**: a redelivered event broke its unique constraint. It now skips events it
has already recorded.

**Added after Phase 2: transfers may arrive in any order.** Behind a broker, a transfer can
arrive after a newer one, for example when it is resent after a failure. Billing used to apply it
to the current ward: a stay of £3,550 could be billed at £650 without an error. It now places
each transfer by the time it happened (`occurred_at`), so every order gives the same invoice.

- Refusing late transfers was the alternative. It would stop the silent error, but the invoice
  would still miss the transfer.
- The admission must still come first and the discharge last. A transfer that arrives after the
  invoice was issued is refused.
- This relies on the clock of one service, Admissions. If that clock is set back between two
  transfers of the same stay, their order is swapped.

### 5. Payments are protected twice against races

- The account row is locked (`SELECT … FOR UPDATE`) while a payment is taken.
- The increment is done in SQL (`paid = paid + amount`), so the `paid ≤ total`
  CHECK constraint applies even if the lock is ever lost.

## Evidence

| Test (PostgreSQL) | Result |
|---|---|
| 10 cashiers pay the full balance at once | exactly 1 succeeds, 9 get 422 |
| Same experiment, **lock removed**, Python increment | **all 10 succeeded**: a lost update, the patient charged 10 times while the account said "paid once" |
| Same experiment, lock removed, SQL increment | the database refused the extra payments (CHECK violation) |
| Admission, transfer and discharge events delivered twice | charged once |
| Three transfers delivered in each of the 6 possible orders | the same invoice every time |

A live run with real Keycloak logins (doctor, admin, receptionist, billing clerk,
auditor) issued, part-paid and settled an ICU invoice of £2,050, then voided the
account of an admission cancelled as entered in error.

## Consequences: the Phase 1 trade-off

The saga's steps run **inside the admission's transaction** (ADR-0003):

- ✅ Admissions and Billing can never disagree. There's no "discharged but not
  invoiced" state, and no retry logic.
- ⚠️ **A billing problem blocks clinical work.** With the ICU tariff missing, *a
  doctor cannot admit a patient to intensive care*. A test pins this down
  deliberately: it's the coupling Phase 2 is meant to remove.
- ⚠️ Billing's work adds latency to every admit, transfer and discharge.

**Phase 2 hypothesis:** with a transactional outbox and a broker, admission always
succeeds and billing catches up seconds later. The cost is eventual consistency, plus
the need for retries, a dead-letter queue and monitoring of "not yet invoiced" stays.
The load and chaos tests will measure both sides.

Also deferred: credit notes for invoiced accounts, insurance claims, partial-day
tariffs, and audit entries for refused payments.
