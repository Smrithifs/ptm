"""Database engine/session management. The ONLY module that touches
engine creation. URL comes from PilotConfig (DATABASE_URL); tests pass an
explicit sqlite URL.
"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

_engine: Engine | None = None
_Session = None


def configure(database_url: str) -> None:
    """Create (or replace) the global engine. Call once at startup.
    In-memory SQLite URLs get a StaticPool so all sessions share one DB."""
    global _engine, _Session
    kwargs = {"future": True}
    if database_url in {"sqlite://", "sqlite:///:memory:"}:
        kwargs.update(connect_args={"check_same_thread": False},
                      poolclass=StaticPool)
    _engine = create_engine(database_url, **kwargs)
    _Session = sessionmaker(bind=_engine, future=True)


def engine() -> Engine:
    if _engine is None:
        raise RuntimeError("pilot.db.configure() has not been called")
    return _engine


def session():
    if _Session is None:
        raise RuntimeError("pilot.db.configure() has not been called")
    return _Session()


def reset() -> None:
    """Test helper: drop the global engine."""
    global _engine, _Session
    _engine = None
    _Session = None
