"""Database tables. Plain SQLAlchemy 2.0 style: one class per table, no relationships yet."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utcnow() -> datetime:
    """Store every time in UTC; convert to IST only when showing it or checking date rules."""
    return datetime.now(timezone.utc)


def new_id() -> str:
    """Random, unguessable id, because conversation ids appear in public URLs (/chat/{id})."""
    return str(uuid.uuid4())


class Shipment(Base):
    """Snapshot of one NDR as read from the TMS. The TMS stays the source of truth."""
    __tablename__ = "shipments"
    # The same AWB exists once per TMS tenant (each API key has its own copy of the data).
    __table_args__ = (UniqueConstraint("tenant_ref", "awb"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_ref: Mapped[str] = mapped_column(String(64), index=True)  # sha256 of the API key, never the key
    awb: Mapped[str] = mapped_column(String(32), index=True)
    ndr_id: Mapped[str] = mapped_column(String(64))
    brand: Mapped[str] = mapped_column(String(100), index=True)
    reason_code: Mapped[str] = mapped_column(String(40), index=True)
    courier_remark: Mapped[str | None] = mapped_column(Text)
    attempt_no: Mapped[int] = mapped_column(Integer)
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payment_mode: Mapped[str] = mapped_column(String(20))
    cod_amount: Mapped[float | None] = mapped_column(Float)
    # Customer data we need to talk to them. Full phone/address stay in the TMS, not here.
    customer_name: Mapped[str | None] = mapped_column(String(100))
    phone_last4: Mapped[str | None] = mapped_column(String(4))
    preferred_language: Mapped[str | None] = mapped_column(String(20))  # often null or wrong
    city: Mapped[str | None] = mapped_column(String(100))
    # sha256 of the phone number, to honour an opt-out across conversations without storing the number.
    phone_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Conversation(Base):
    """One chat with one customer about one shipment."""
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), index=True)
    # For the ops console: active | resolved | ops_queue | closed | opted_out
    status: Mapped[str] = mapped_column(String(30), default="active", index=True)
    # Where the dialogue is (app/conversation.py): opening | understanding | checking | confirming
    # | acting | closed. Stored so a restart loses nothing (decision G9).
    state: Mapped[str] = mapped_column(String(20), default="opening")
    # The choice being collected or read back, e.g. {"intent": "reattempt", "day_offset": 1, "slot": "evening"}.
    pending: Mapped[dict | None] = mapped_column(JSON)
    rto_checked: Mapped[bool] = mapped_column(default=False)  # the one return check + read-back was shown (G4)
    final_outcome: Mapped[str | None] = mapped_column(String(30))  # rto | opt_out | reattempt: no later writes (G5)
    # Why it is in the ops queue: no_reply | unserviceable | unconfirmed | blocked_write | write_refused | tms_unavailable
    ops_reason: Mapped[str | None] = mapped_column(String(30))
    silenced: Mapped[bool] = mapped_column(default=False)  # opted out or closed after abuse: never reply
    # A write that got no clear answer: {"action", "fields", "idempotency_key"}, for a later retry (B4).
    unconfirmed_write: Mapped[dict | None] = mapped_column(JSON)
    language: Mapped[str | None] = mapped_column(String(20))  # detected from the customer's replies
    outcome: Mapped[str | None] = mapped_column(String(30))  # one of the 9 outcome labels
    outcome_fields: Mapped[dict | None] = mapped_column(JSON)  # e.g. {"day_offset": 1, "slot": "morning"}
    assigned_to: Mapped[str] = mapped_column(String(50), default="bot")  # "bot" or an ops username
    # The TMS key this conversation must use for write-back, Fernet-encrypted (app/crypto.py).
    tms_key_encrypted: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_customer_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # at most one reminder
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # for time-to-resolve


class Message(Base):
    """One chat bubble."""
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    sender: Mapped[str] = mapped_column(String(20))  # customer | bot | agent (a human on the desk)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Event(Base):
    """Per-shipment timeline: NDR seen, messages, LLM calls, validations, TMS writes, takeovers..."""
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), index=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), index=True)
    type: Mapped[str] = mapped_column(String(40))  # e.g. ndr_seen, tms_write_attempt, tms_write_ok
    detail: Mapped[dict | None] = mapped_column(JSON)  # masked data only, never raw phone/address
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OptOut(Base):
    """A customer who said STOP. Checked before sending any message."""
    __tablename__ = "opt_outs"
    __table_args__ = (UniqueConstraint("tenant_ref", "phone_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_ref: Mapped[str] = mapped_column(String(64))
    phone_hash: Mapped[str] = mapped_column(String(64))  # sha256 of the phone, so no raw number is stored
    awb: Mapped[str] = mapped_column(String(32))  # the shipment where they opted out
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LlmUsage(Base):
    """Tokens and cost of every LLM call, for the ₹-per-rescue metric."""
    __tablename__ = "llm_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), index=True)
    model: Mapped[str] = mapped_column(String(100))
    prompt_tokens: Mapped[int] = mapped_column(Integer)
    completion_tokens: Mapped[int] = mapped_column(Integer)
    cost_inr: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
