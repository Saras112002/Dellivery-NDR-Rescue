"""The ops console (CLAUDE.md M5): sign-in, the conversation list, one conversation with its timeline
and takeover, and the metrics. Server-rendered pages (Jinja2) plus small JSON routes for actions.

Pages redirect to the sign-in page when there is no valid session; JSON routes answer 401.
"""
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.auth import COOKIE_NAME, SESSION_SECONDS, check_password, make_session, read_session

log = logging.getLogger(__name__)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
router = APIRouter(prefix="/console")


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
def conversation_list(request: Request):
    user = page_user(request)
    if user is None:
        return to_login()
    return templates.TemplateResponse(request, "console_list.html", {"user": user})
