"""FastAPI entry point. Run locally with: uvicorn app.main:app --reload"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

from app import chat, console, eval_api, jobs, models  # noqa: F401  (importing models registers the tables on Base)
from app.crypto import check_secret
from app.config import settings
from app.db import Base, engine

# Show the app's own messages (poller, reminders, TMS calls) in the host's logs. httpx would log every
# full URL, including pincodes, so it only logs warnings; our TMS client logs a safe line instead.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_secret()  # stop now, with how to fix it, rather than a 500 at the first sign-in (F11)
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


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    """A plain landing page: what this is and where to go. No data and no secrets on it."""
    return console.templates.TemplateResponse(request, "home.html", {"user": None})


@app.get("/health")
def health():
    """Used by Render's health check and the external pinger that keeps the app awake."""
    return {"status": "ok"}
