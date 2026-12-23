"""Database engine, session factory and the request-scoped unit of work."""

from collections.abc import AsyncIterator, Callable
from contextvars import ContextVar
from typing import Any

from anyio import CapacityLimiter, to_thread
from fastapi import Request
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

_IN_MEMORY_SQLITE = {"sqlite://", "sqlite:///:memory:"}


class Base(DeclarativeBase):
    """Declarative base shared by every module's models."""


class Database:
    def __init__(
        self,
        url: str,
        *,
        pool_size: int = 5,
        max_overflow: int = 10,
        pool_timeout_seconds: float = 30.0,
    ) -> None:
        # Errors are logged in full, and a statement's values can be patient data. This hides
        # SQLAlchemy's copy of them; PostgreSQL's own DETAIL line can still name a value.
        engine_kwargs: dict[str, Any] = {"hide_parameters": True}
        if not url.startswith("sqlite"):
            engine_kwargs |= {
                "pool_size": pool_size,
                "max_overflow": max_overflow,
                "pool_timeout": pool_timeout_seconds,
            }
        else:
            # FastAPI runs sync endpoints in a thread pool.
            engine_kwargs["connect_args"] = {"check_same_thread": False}
            if url in _IN_MEMORY_SQLITE:
                # Share one connection so the in-memory database survives between requests.
                engine_kwargs["poolclass"] = StaticPool
        self.engine = create_engine(url, **engine_kwargs)
        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def create_schema(self) -> None:
        # For throwaway test databases (HMS_AUTO_CREATE_SCHEMA). Alembic migrates real ones.
        Base.metadata.create_all(self.engine)


# The current request's session, so TransactionalRoute can commit it (see routing.py).
request_session: ContextVar[Session | None] = ContextVar("request_session", default=None)


async def get_session(request: Request) -> AsyncIterator[Session]:
    """One session and one transaction per request: commit on success, roll back on error.

    The commit normally happens earlier, in the endpoint's own thread (TransactionalRoute),
    so locks are released before the response is built. Committing again here is a no-op
    then, and a safety net for any route that commits nothing itself.

    This dependency is async so the session it records is visible to the endpoint's
    thread; creating a session does no I/O. The blocking steps at the end run in a
    thread outside the shared pool's limit, as FastAPI does for its own teardowns, so
    they can never wait behind requests that are themselves waiting on this one.
    """
    session: Session = request.app.state.db.session_factory()
    request_session.set(session)
    try:
        yield session
        await _outside_pool_limit(session.commit)
    except Exception:
        await _outside_pool_limit(session.rollback)
        raise
    finally:
        await _outside_pool_limit(session.close)


async def _outside_pool_limit(blocking_call: Callable[[], Any]) -> None:
    await to_thread.run_sync(blocking_call, limiter=CapacityLimiter(1))
