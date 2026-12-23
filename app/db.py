"""Database connection: one engine and a session factory, shared by the whole app."""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings


def _normalise_url(url: str) -> str:
    """Neon gives 'postgresql://...'; SQLAlchemy needs to be told to use the psycopg (v3) driver."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def make_engine(url: str):
    url = _normalise_url(url)
    if url.startswith("sqlite"):
        # FastAPI may use a session from a different thread than the one that opened it.
        return create_engine(url, connect_args={"check_same_thread": False})
    # pool_pre_ping: Neon closes idle connections, so test each one before using it.
    return create_engine(url, pool_pre_ping=True)


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    """Parent class of every table in app/models.py."""
