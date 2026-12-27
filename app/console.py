"""The ops console (CLAUDE.md M5): sign-in, the conversation list, one conversation with its timeline
and takeover, and the metrics. Server-rendered pages (Jinja2) plus small JSON routes for actions.

Pages redirect to the sign-in page when there is no valid session; JSON routes answer 401.
"""
import logging
from pathlib import Path

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import COOKIE_NAME, SESSION_SECONDS, check_password, desk_user, make_session, read_session
from app.config import settings
from app.conversation import ConversationBrain
from app.crypto import fingerprint
from app.deps import get_brain, get_session
from app import brands, labels
from app.metrics import compute_metrics
from app.poller import start_chat
from app.shipments import save_shipment
from app.tms_client import TmsError, TmsUnavailable
from app.models import Conversation, Event, LlmUsage, Message, Shipment
from app.timeutils import IST, as_utc

log = logging.getLogger(__name__)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
router = APIRouter(prefix="/console")
LIST_LIMIT = 200
FILTERS = ("status", "reason", "brand", "language")


def ist(moment: datetime | None) -> str:
    """Show a stored (UTC) time in Indian time, e.g. "24 Dec 10:05"."""
    if moment is None:
        return ""
    return as_utc(moment).astimezone(IST).strftime("%d %b %H:%M")


templates.env.filters["ist"] = ist
# Plain-English names for the raw codes (app/labels.py); the pages keep the code in a tooltip.
templates.env.filters["reason_label"] = lambda code: labels.label(labels.REASONS, code)
templates.env.filters["status_label"] = lambda code: labels.label(labels.STATUSES, code)
templates.env.filters["outcome_label"] = lambda code: labels.label(labels.OUTCOMES, code)
templates.env.filters["language_label"] = lambda code: labels.label(labels.LANGUAGES, code)
templates.env.filters["ops_reason_label"] = lambda code: labels.label(labels.OPS_REASONS, code)
templates.env.filters["duration"] = labels.duration
templates.env.globals["stage_label"] = labels.stage_label
templates.env.globals["describe_event"] = labels.describe_event
templates.env.globals["action_names"] = labels.ACTIONS


class Login(BaseModel):
    name: str
    password: str


class Reply(BaseModel):
    text: str


class StartChat(BaseModel):
    awb: str


class DemoChat(BaseModel):
    reason_code: str
    language: str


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
    # Summary cards at the top: across every conversation, not just the filtered ones.
    m = compute_metrics(session)
    summary = {"in_progress": session.query(Conversation).filter_by(status="active").count(),
               "waiting": m["in_ops_queue"], "resolved": m["resolved"], "rescued_pct": m["rescued_pct"]}
    return templates.TemplateResponse(request, "console_list.html", {
        "user": user, "rows": rows, "options": options, "chosen": chosen, "limit": LIST_LIMIT,
        "reasons": labels.REASONS, "languages": labels.LANGUAGES, "summary": summary})


# --- One conversation: details, messages, timeline, takeover --------------------------------------

def _get_conversation(session: Session, conversation_id: str) -> Conversation:
    convo = session.get(Conversation, conversation_id)
    if convo is None:
        raise HTTPException(status_code=404, detail="Unknown conversation")
    return convo


def _event(session: Session, convo: Conversation, type_: str, detail: dict) -> None:
    session.add(Event(shipment_id=convo.shipment_id, conversation_id=convo.id, type=type_, detail=detail))


@router.get("/conversations/{conversation_id}")
def conversation_view(conversation_id: str, request: Request, session: Session = Depends(get_session)):
    user = page_user(request)
    if user is None:
        return to_login()
    convo = _get_conversation(session, conversation_id)
    ship = session.get(Shipment, convo.shipment_id)
    messages = session.query(Message).filter_by(conversation_id=convo.id).order_by(Message.id).all()
    # The whole shipment's timeline, so steps from an earlier conversation on it show too.
    events = session.query(Event).filter_by(shipment_id=ship.id).order_by(Event.id).all()
    cost = sum(u.cost_inr for u in session.query(LlmUsage).filter_by(conversation_id=convo.id))
    return templates.TemplateResponse(request, "console_conversation.html", {
        "user": user, "convo": convo, "ship": ship, "messages": messages, "events": events, "cost": cost,
        "brand_rules": brands.rules_for(ship.brand), "brand_custom": ship.brand in brands.BRANDS})


@router.post("/api/conversations/{conversation_id}/takeover")
def take_over(conversation_id: str, user: str = Depends(desk_user), session: Session = Depends(get_session)):
    """A person takes the chat; from now on the bot stays silent in it (ConversationBrain.handle)."""
    convo = _get_conversation(session, conversation_id)
    if convo.assigned_to not in ("bot", user):
        raise HTTPException(status_code=409, detail=f"Already taken over by {convo.assigned_to}")
    convo.assigned_to = user
    _event(session, convo, "takeover", {"by": user})
    session.commit()
    return {"assigned_to": user}


@router.post("/api/conversations/{conversation_id}/reply")
def reply(conversation_id: str, body: Reply, user: str = Depends(desk_user), session: Session = Depends(get_session)):
    """A message from the person who took over. Never to a customer who opted out."""
    convo = _get_conversation(session, conversation_id)
    text = body.text.strip()
    if convo.assigned_to != user:
        raise HTTPException(status_code=409, detail="Take over the conversation first")
    if convo.status == "opted_out":
        raise HTTPException(status_code=409, detail="The customer opted out: no more messages")
    if not text:
        raise HTTPException(status_code=422, detail="Empty message")
    session.add(Message(conversation_id=convo.id, sender="agent", text=text[:2000]))
    _event(session, convo, "agent_message", {"by": user, "length": len(text)})
    session.commit()
    return {"ok": True}


@router.post("/api/conversations/{conversation_id}/release")
def hand_back(conversation_id: str, user: str = Depends(desk_user), session: Session = Depends(get_session)):
    """Give the chat back to the bot. A chat in the ops queue or closed after abuse is reopened (G2);
    an opted-out chat stays silent forever."""
    convo = _get_conversation(session, conversation_id)
    convo.assigned_to = "bot"
    if convo.status in ("ops_queue", "closed"):
        convo.status, convo.ops_reason, convo.silenced = "active", None, False
        if convo.state == "closed":
            convo.state = "understanding"
    _event(session, convo, "released_to_bot", {"by": user})
    session.commit()
    return {"assigned_to": "bot", "status": convo.status}


@router.get("/metrics")
def metrics_page(request: Request, session: Session = Depends(get_session)):
    user = page_user(request)
    if user is None:
        return to_login()
    return templates.TemplateResponse(request, "console_metrics.html", {"user": user, "m": compute_metrics(session)})


@router.post("/api/start")
def start_chat_for_awb(body: StartChat, user: str = Depends(desk_user),
                       brain: ConversationBrain = Depends(get_brain)):
    """B1: start a chat for a failed delivery in OUR sandbox, e.g. one saved by the poller's first run.
    If that shipment already has an open chat, return it instead of starting a second one."""
    session, api_key, awb = brain.db, settings.tms_api_key.get_secret_value(), body.awb.strip()
    ship = session.query(Shipment).filter_by(tenant_ref=fingerprint(api_key), awb=awb).one_or_none()
    if ship is None:
        try:
            ndr = brain.tms.find_ndr(api_key, awb)
        except (TmsError, TmsUnavailable):
            raise HTTPException(status_code=502, detail="Could not reach the courier's system; try again")
        if ndr is None:
            raise HTTPException(status_code=404, detail=f"No failed delivery found for {awb}")
        ship = save_shipment(session, api_key, ndr)
    open_chat = (session.query(Conversation).filter_by(shipment_id=ship.id)
                 .filter(Conversation.status.in_(("active", "ops_queue"))).first())
    if open_chat:
        return {"conversation_id": open_chat.id, "existing": True}
    convo = start_chat(session, brain, ship, f"console:{user}", opt_out_scope="parcel")  # G12
    return {"conversation_id": convo.id, "existing": False}


@router.post("/api/demo")
def start_demo_chat(body: DemoChat, user: str = Depends(desk_user),
                    brain: ConversationBrain = Depends(get_brain)):
    """Try the agent without a tracking number: create a test failed delivery in OUR sandbox
    (POST /v1/sandbox/ndr, with TMS_API_KEY, never a judge's key), save it, start the chat and
    hand back the customer chat link. Saving it first means the poller sees it as known and
    does not start a second chat for it."""
    if body.reason_code not in labels.REASONS:
        raise HTTPException(status_code=422, detail="Unknown failure reason")
    if body.language not in labels.LANGUAGES:
        raise HTTPException(status_code=422, detail="Unknown language")
    session, api_key = brain.db, settings.tms_api_key.get_secret_value()
    try:
        ndr = brain.tms.create_sandbox_ndr(api_key, body.reason_code, body.language, customer_name="Demo Customer")
    except (TmsError, TmsUnavailable):
        raise HTTPException(status_code=502, detail="Could not reach the courier's system; try again")
    ship = save_shipment(session, api_key, ndr)
    convo = start_chat(session, brain, ship, f"demo:{user}", opt_out_scope="parcel")  # G12
    return {"conversation_id": convo.id, "awb": ship.awb, "chat_url": f"/chat/{convo.id}"}
