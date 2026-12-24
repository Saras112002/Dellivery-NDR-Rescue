"""Shared building blocks for the web routes (judges' endpoints, chat page, console).

Each is a FastAPI dependency, so tests and scripts/replay_samples.py can swap one out with
app.dependency_overrides (for example, a pretend TMS or a fixed clock).
"""
from datetime import datetime, timezone

from fastapi import Depends

from app.conversation import ConversationBrain
from app.db import SessionLocal
from app.llm import StubLanguageModel
from app.tms_client import TmsClient


def get_session():
    with SessionLocal() as session:
        yield session


_tms_client: TmsClient | None = None


def get_tms():
    """One shared client, so every request uses the same rate limiter (C1)."""
    global _tms_client
    if _tms_client is None:
        _tms_client = TmsClient()
    return _tms_client


def get_language_model():
    # The stub until the OpenRouter model exists; it then plugs in here, behind the same method.
    return StubLanguageModel()


def get_clock():
    return lambda: datetime.now(timezone.utc)


def get_brain(session=Depends(get_session), tms=Depends(get_tms), llm=Depends(get_language_model),
              now=Depends(get_clock)) -> ConversationBrain:
    return ConversationBrain(session, tms, llm, now=now)


