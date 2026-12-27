"""The customer's web chat (CLAUDE.md "Customer channel"): a WhatsApp-style page per conversation.

  GET  /chat/{id}                 the page (plain HTML plus a little JavaScript)
  GET  /api/chat/{id}             every message so far, plus the buttons to show
  POST /api/chat/{id}/messages    {"text", "choice"?}: one customer message; replies after acting

There is no login: the conversation id is a random, unguessable number (decision A8), sent only to
that customer. The page asks for new messages every few seconds, so reminders and messages from
the desk appear without a reload.
"""
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app import brands, replies
from app.conversation import ConversationBrain
from app.deps import get_brain
from app.llm import SLOTS
from app.models import Conversation, Message, Shipment
from app.timeutils import IST, allowed_reattempt_dates, as_utc, open_slots, today_ist

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
router = APIRouter()


class ChatMessage(BaseModel):
    text: str
    choice: dict | None = None  # from a tapped button only, e.g. {"day_offset": 1} or {"slot": "evening"}


def _conversation(brain: ConversationBrain, conversation_id: str) -> Conversation:
    convo = brain.db.get(Conversation, conversation_id)
    if convo is None:
        raise HTTPException(status_code=404, detail="Unknown conversation")
    return convo


def _buttons(brain: ConversationBrain, convo: Conversation) -> list[dict]:
    """Date and slot buttons while the bot is collecting a delivery day; a Yes button while it waits
    for a confirmation. None once the chat is finished, silenced or handed to a person."""
    if convo.silenced or convo.assigned_to != "bot" or convo.status not in ("active", "resolved") \
            or convo.final_outcome:
        return []
    lang = convo.language
    if convo.state == "confirming":
        # The chip sends its own label ("हाँ", "ஆம்" or "Yes"); all three are in rules.YES_PHRASES.
        label = {"hi": "हाँ", "ta": "ஆம்"}.get(lang, "Yes")
        return [{"label": label, "text": label}]
    today = today_ist(brain.now())
    days = [{"label": replies.format_date(day, lang), "text": replies.format_date(day, lang),
             "choice": {"day_offset": (day - today).days}} for day in allowed_reattempt_dates(brain.now())]
    # Once the customer has picked today, show only today's slots that have not started (D12).
    pending = convo.pending or {}
    picked = pending.get("day_offset")
    shown = open_slots(today + timedelta(days=picked), brain.now()) if picked is not None else SLOTS
    brand_slots = brands.rules_for(brain.db.get(Shipment, convo.shipment_id).brand).slots
    shown = [slot for slot in shown if slot in brand_slots]  # only the brand's slots (G13)
    slots = [{"label": replies.slot_name(slot, lang), "text": replies.slot_name(slot, lang),
              "choice": {"slot": slot}} for slot in shown]
    # Only the chips for the question being asked: a day is chosen -> slots; a slot is chosen -> days.
    if picked is not None and not pending.get("slot"):
        return slots
    if pending.get("slot") and picked is None:
        return days
    return days + slots


@router.get("/chat/{conversation_id}")
def chat_page(request: Request, conversation_id: str, brain: ConversationBrain = Depends(get_brain)):
    convo = _conversation(brain, conversation_id)
    ship = brain.db.get(Shipment, convo.shipment_id)
    return templates.TemplateResponse(request, "chat.html", {"conversation_id": convo.id, "brand": ship.brand})


@router.get("/api/chat/{conversation_id}")
def chat_state(conversation_id: str, brain: ConversationBrain = Depends(get_brain)):
    convo = _conversation(brain, conversation_id)
    messages = (brain.db.query(Message).filter_by(conversation_id=convo.id).order_by(Message.id).all())
    # "times" sits beside "messages" (same order), so the message shape stays exactly as before.
    return {"messages": [{"sender": m.sender, "text": m.text} for m in messages],
            "times": [as_utc(m.created_at).astimezone(IST).strftime("%H:%M") for m in messages],
            "buttons": _buttons(brain, convo)}


@router.post("/api/chat/{conversation_id}/messages")
def chat_send(conversation_id: str, body: ChatMessage, brain: ConversationBrain = Depends(get_brain)):
    convo = _conversation(brain, conversation_id)
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Empty message")
    return {"messages": [{"text": m} for m in brain.handle(convo, text[:1000], choice=body.choice)]}
