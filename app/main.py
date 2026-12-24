"""FastAPI entry point. Run locally with: uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import chat, console, eval_api, jobs, models  # noqa: F401  (importing models registers the tables on Base)
from app.config import settings
from app.db import Base, engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create any missing tables at startup. No migrations: create_all never alters existing tables.
    Base.metadata.create_all(engine)
    scheduler = jobs.start_scheduler() if settings.jobs_enabled else None
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)
app.include_router(eval_api.router)  # answers 404 unless EVAL_HOOKS_ENABLED=true
app.include_router(chat.router)
app.include_router(console.router)


@app.get("/health")
def health():
    """Used by Render's health check and the external pinger that keeps the app awake."""
    return {"status": "ok"}
