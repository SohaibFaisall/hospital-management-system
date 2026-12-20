"""Database engine, session factory and the request-scoped unit of work."""

from collections.abc import Iterator
from typing import Any

from fastapi import Request
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

_IN_MEMORY_SQLITE = {"sqlite://", "sqlite:///:memory:"}


class Base(DeclarativeBase):
    """Declarative base shared by every module's models."""


class Database:
    def __init__(self, url: str) -> None:
        engine_kwargs: dict[str, Any] = {}
        if url.startswith("sqlite"):
            # FastAPI runs sync endpoints in a thread pool.
            engine_kwargs["connect_args"] = {"check_same_thread": False}
            if url in _IN_MEMORY_SQLITE:
                # Share one connection so the in-memory database survives between requests.
                engine_kwargs["poolclass"] = StaticPool
        self.engine = create_engine(url, **engine_kwargs)
        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def create_schema(self) -> None:
        # Phase 1 convenience. Replace with Alembic migrations before PostgreSQL experiments.
        Base.metadata.create_all(self.engine)


def get_session(request: Request) -> Iterator[Session]:
    """One session and one transaction per request: commit on success, roll back on error."""
    session: Session = request.app.state.db.session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
