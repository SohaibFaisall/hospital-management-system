# ADR-0002: Python with FastAPI, SQLAlchemy 2 and Pydantic 2

- **Status:** Accepted (database choice amended by ADR-0006)
- **Date:** 2026-12-20

## Context

The author works in Python. The stack must be productive, well documented, typed,
and able to support a later move to microservices and PostgreSQL.

## Decision

| Concern | Choice | Why |
|---|---|---|
| Web framework | FastAPI | Typed request/response models, automatic OpenAPI docs, dependency injection |
| ORM | SQLAlchemy 2.0 (sync) | Mature, typed `Mapped[]` models, works with SQLite and PostgreSQL |
| Validation | Pydantic 2 | Shared with FastAPI; strict input validation at the edge |
| Config | pydantic-settings | 12-factor config from env vars (`HMS_*`) |
| Tests | pytest + FastAPI TestClient | Fast in-memory SQLite per test |
| Lint/format | Ruff | One fast tool for both |

Synchronous SQLAlchemy is used instead of async. The workload is CRUD over a
relational database, and FastAPI runs sync endpoints in a thread pool. This keeps
the code simpler. Async can be evaluated later as a separate experiment.

## Consequences

- ✅ Interactive API docs at `/docs` for free, which helps with demos.
- ✅ SQLite in development, PostgreSQL in experiments, same code.
- ⚠️ SQLite ignores `SELECT … FOR UPDATE`. Concurrency guarantees for
  double-booking are only fully enforced on PostgreSQL (see ADR-0003 notes).
