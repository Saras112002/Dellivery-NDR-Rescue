"""The two endpoints the judges' tests call. Names and shapes must match CLAUDE.md exactly:

  POST /api/eval/conversations                  {"awb", "tms_api_key"}
       -> {"conversation_id", "messages": [{"text"}]}
  POST /api/eval/conversations/{id}/messages    {"text"}
       -> {"messages": [{"text"}]}   only after every action, including the TMS write, is done

They answer 404 unless EVAL_HOOKS_ENABLED=true. Plain `def` (not `async def`): FastAPI runs them in
a worker thread, so a slow TMS call blocks only this request, and the reply waits for the write.

The judges' key arrives only in the first call. It is stored Fernet-encrypted on the conversation
(app/crypto.py) and decrypted only when a TMS call needs it. It is never logged or returned.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.config import settings
from app.conversation import ConversationBrain
from app.crypto import encrypt_key
from app.db import SessionLocal
from app.llm import StubLanguageModel
from app.models import Conversation, Event
from app.shipments import save_shipment
from app.tms_client import TmsClient, TmsError, TmsUnavailable


class StartRequest(BaseModel):
    awb: str
    tms_api_key: str


class MessageRequest(BaseModel):
    text: str


def require_eval_enabled():
    if not settings.eval_hooks_enabled:
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(prefix="/api/eval", dependencies=[Depends(require_eval_enabled)])


# --- Dependencies. Tests and the replay script swap these with app.dependency_overrides. ---------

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


def _texts(messages: list[str]) -> list[dict]:
    return [{"text": m} for m in messages]


# --- Endpoints -----------------------------------------------------------------------------------

@router.post("/conversations")
def start_conversation(body: StartRequest, brain: ConversationBrain = Depends(get_brain)):
    """Read this AWB's NDR from the TMS with the judges' key, then send the opening message."""
    key, awb = body.tms_api_key.strip(), body.awb.strip()
    try:
        ndr = brain.tms.find_ndr(key, awb)
    except TmsError as e:
        # 401 (bad key) and 404 pass through; anything else is the TMS's problem, not the caller's.
        raise HTTPException(status_code=e.status if e.status in (401, 404) else 502, detail=e.code)
    except TmsUnavailable:
        raise HTTPException(status_code=503, detail="The courier system did not answer; please retry.")
    if ndr is None:
        raise HTTPException(status_code=404, detail=f"No NDR found for AWB {awb}")

    session = brain.db
    ship = save_shipment(session, key, ndr)
    convo = Conversation(shipment_id=ship.id, tms_key_encrypted=encrypt_key(key))
    session.add(convo)
    session.flush()
    session.add(Event(shipment_id=ship.id, conversation_id=convo.id, type="ndr_seen",
                      detail={"source": "eval", "reason_code": ship.reason_code, "attempt_no": ship.attempt_no}))
    messages = brain.start(convo)  # saves everything
    return {"conversation_id": convo.id, "messages": _texts(messages)}


@router.post("/conversations/{conversation_id}/messages")
def send_message(conversation_id: str, body: MessageRequest, brain: ConversationBrain = Depends(get_brain)):
    """Deliver one customer message. Returns only after the brain has finished acting."""
    convo = brain.db.get(Conversation, conversation_id)
    if convo is None:
        raise HTTPException(status_code=404, detail="Unknown conversation")
    return {"messages": _texts(brain.handle(convo, body.text))}
