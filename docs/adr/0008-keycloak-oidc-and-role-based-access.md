# ADR-0008: Keycloak (OpenID Connect) for identity, least-privilege roles in the API

- **Status:** Accepted
- **Date:** 2026-12-20
- **Replaces:** the `X-Actor-Id` header placeholder
- **Amended by:** ADR-0009 (adds the `billing` role: accounts and payments only)

## Context

Until now, callers simply *stated* who they were in an `X-Actor-Id` header. The audit
log, the system's main privacy guarantee, recorded whatever name the caller chose.
A hospital system needs real authentication, and access that follows the job: a
receptionist books appointments but doesn't discharge patients, and an IT
administrator keeps the wards running but has no reason to read medical records.

## Decision

### 1. Delegate identity to Keycloak; the API only verifies tokens

- **Keycloak 26** runs in Docker with an `hms` realm imported from
  `docker/keycloak/hms-realm.json`: 5 roles, 5 demo users, 2 clients.
- The API **never handles passwords**. It verifies each request's JWT access token:
  - **signature**: RS256, against Keycloak's published keys (JWKS), cached for 1 hour
  - **issuer**: must be the `hms` realm
  - **audience**: must be `hms-api`, so a token minted for another system is refused
  - **expiry**: 5-minute tokens, 30 s clock-skew allowance
  - **algorithm**: fixed to RS256, never read from the token (blocks `alg=none` and
    key-confusion attacks)
- The audit log's actor is the token's `preferred_username`, so it can't be spoofed.
- Clients: `hms-web` (public, authorization code + **PKCE**, used by the Swagger
  "Authorize" button) and `hms-api` (audience only, can't log in).

### 2. Role-based access, least privilege, declared per route

| Endpoint group | Receptionist | Nurse | Doctor | Admin | Auditor |
|---|:-:|:-:|:-:|:-:|:-:|
| Register patient | ✅ | | | | |
| Search / read patient | ✅ | ✅ | ✅ | | |
| FHIR export | | ✅ | ✅ | | |
| Add practitioner, ward, bed | | | | ✅ | |
| List practitioners, wards, beds | ✅ | ✅ | ✅ | ✅ | |
| Book / cancel appointment | ✅ | | ✅ | | |
| View appointments, admissions | ✅ | ✅ | ✅ | | |
| Bed housekeeping status | | ✅ | | ✅ | |
| Admit, discharge | | | ✅ | | |
| Transfer | | ✅ | ✅ | | |
| Audit log, chain verification | | | | | ✅ |

Notable choices:
- **Admins can't read patient records.** Running the hospital's infrastructure isn't
  a reason to see clinical data.
- **Auditors see only the audit log**, which holds event metadata and IDs, not
  medical content. Separation of duties: auditors don't treat, clinicians don't audit.

### 3. Fitness tests keep it that way

- Every endpoint in the OpenAPI schema is called without a token and must return 401.
  A route added without protection fails the build.
- The test access matrix must list exactly the API's endpoints, so a new endpoint
  fails until its roles are decided.
- Each endpoint is called as each role: allowed roles pass the check, others get 403.
- Removing one role check during development made two of these tests fail.

## Evidence (live, against Keycloak 26.4)

A scripted day with the five demo users passed every step: the admin creates a ward
but is refused the patient's record; the receptionist registers but can't admit; the
doctor admits and discharges; the nurse reads the FHIR record but can't discharge;
the auditor sees a trail naming each real user and a valid chain.

**Identity-provider outage** (Keycloak stopped):

| API instance | Result |
|---|---|
| Already running, signing keys cached | Existing tokens keep working (200) |
| Started during the outage | `503 Identity provider is unreachable`, not a misleading 401 |

So the monolith tolerates a Keycloak outage for already-logged-in users until their
tokens expire. That's a baseline for comparing fault isolation in Phase 2.

## Consequences

- ✅ Audit entries name a verified person. Access follows job role.
- ✅ Standard OIDC: any OIDC provider (Entra ID, Auth0) could replace Keycloak by
  changing settings, not code.
- ⚠️ Keycloak needs about 600 MB of RAM. Docker Desktop's 2 GB is enough for
  PostgreSQL plus Keycloak, but tight for Phase 2.
- ⚠️ Roles are coarse. "A nurse may read only patients on her own ward" needs
  attribute-based rules, a planned extension.
- ⚠️ Denied attempts return 403 but aren't yet written to the audit log. Recording
  them needs a separate transaction, since the failed request rolls back.
- ⚠️ The demo users' passwords (`hms-demo`) are in the realm file on purpose. They
  are for this local, synthetic-data setup only.
