# ADR-0001: Start with a modular monolith

- **Status:** Accepted
- **Date:** 2026-12-20

## Context

The research goal is to compare a monolithic and a microservices version of the
same hospital system. One of them has to be built first. Starting with
microservices means designing service boundaries before the domain is
understood, and paying for distributed-system complexity (network failures,
eventual consistency, deployment) from day one.

## Decision

Build a **modular monolith** first: one deployable FastAPI application split
into modules (`patients`, `scheduling`, `audit`, …). Each module:

- owns its database tables (no foreign keys across modules, see ADR-0005);
- exposes a small `public.py` for synchronous queries from other modules;
- announces state changes as domain events defined in `events.py`.

An automated test (`tests/test_architecture.py`) fails the build if a module
imports another module's internals.

## Consequences

- ✅ Fast to build and debug: one process, one database, one transaction.
- ✅ The boundaries become the "seams" for the microservices version, so the
  comparison is fair: same domain model, different deployment.
- ⚠️ Discipline matters. Without the architecture test, modules would slowly
  couple together.
- ⚠️ Scaling is all-or-nothing until Phase 2.
