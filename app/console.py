"""The ops console (CLAUDE.md M5): sign-in, the conversation list, one conversation with its timeline
and takeover, and the metrics. Server-rendered pages (Jinja2) plus small JSON routes for actions.

Pages redirect to the sign-in page when there is no valid session; JSON routes answer 401.
"""
import logging
from pathlib import Path

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import COOKIE_NAME, SESSION_SECONDS, check_password, make_session, read_session
from app.deps import get_session
from app.models import Conversation, Shipment
from app.timeutils import IST

log = logging.getLogger(__name__)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
router = APIRouter(prefix="/console")
LIST_LIMIT = 200
FILTERS = ("status", "reason", "brand", "language")


def ist(moment: datetime | None) -> str:
    """Show a stored (UTC) time in Indian time, e.g. "24 Dec 10:05"."""
    if moment is None:
        return ""
    if moment.tzinfo is None:  # SQLite gives times back without a zone; we store UTC
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(IST).strftime("%d %b %H:%M")


templates.env.filters["ist"] = ist


class Login(BaseModel):
    name: str
    password: str


def page_user(request: Request) -> str | None:
    return read_session(request.cookies.get(COOKIE_NAME))


def to_login() -> RedirectResponse:
    return RedirectResponse("/console/login", status_code=303)


@router.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"user": None})


@router.post("/api/login")
def login(body: Login, request: Request, response: Response):
    if not check_password(body.name, body.password):
        log.info("Console sign-in refused")  # never log the name or password tried
        raise HTTPException(status_code=401, detail="Wrong name or password")
    response.set_cookie(COOKIE_NAME, make_session(body.name), max_age=SESSION_SECONDS, httponly=True,
                        samesite="lax", secure=request.url.scheme == "https")
    return {"name": body.name}


@router.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {}


@router.get("")
def conversation_list(request: Request, status: str = "", reason: str = "", brand: str = "", language: str = "",
                      session: Session = Depends(get_session)):
    """Newest conversations first, filtered by status, failure reason, brand and language."""
    user = page_user(request)
    if user is None:
        return to_login()
    query = session.query(Conversation, Shipment).join(Shipment, Conversation.shipment_id == Shipment.id)
    if status:
        query = query.filter(Conversation.status == status)
    if reason:
        query = query.filter(Shipment.reason_code == reason)
    if brand:
        query = query.filter(Shipment.brand == brand)
    if language:
        query = query.filter(Conversation.language == language)
    rows = query.order_by(Conversation.created_at.desc()).limit(LIST_LIMIT).all()

    def choices(column):
        return sorted(v for (v,) in session.query(column).distinct() if v)

    options = {"status": choices(Conversation.status), "reason": choices(Shipment.reason_code),
               "brand": choices(Shipment.brand), "language": choices(Conversation.language)}
    chosen = {"status": status, "reason": reason, "brand": brand, "language": language}
    return templates.TemplateResponse(request, "console_list.html", {
        "user": user, "rows": rows, "options": options, "chosen": chosen, "limit": LIST_LIMIT})
