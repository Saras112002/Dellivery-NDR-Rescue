"""Background jobs that run inside the app (one copy only, decision C14).

The reminder job (B7, B8): every 15 seconds, look at every active conversation the bot owns.
  - No customer reply for REMINDER_AFTER_MIN since the bot's last message -> ONE reminder.
  - Still silent OPS_QUEUE_AFTER_MIN after that -> hand to the ops queue (outcome no_reply).
  - Never more than one reminder per conversation: no spam.
The decisions themselves are in ConversationBrain.on_silence; this file only decides WHEN.

A reply after the hand-over brings the bot back (B9, handled in ConversationBrain.handle).
"""
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.conversation import ConversationBrain
from app.db import SessionLocal
from app.llm import StubLanguageModel
from app.models import Conversation, Message
from app.poller import poll_once
from app.tms_client import TmsClient
from app.timeutils import as_utc

log = logging.getLogger(__name__)

REMINDER_CHECK_SECONDS = 15


def run_reminders(session: Session, now: datetime) -> int:
    """One pass of the reminder job. Returns how many conversations it acted on."""
    reminder_after = timedelta(minutes=settings.reminder_after_min)
    ops_after = timedelta(minutes=settings.ops_queue_after_min)
    # Silence handling never calls the courier's system or the language model.
    brain = ConversationBrain(session, tms=None, llm=None, now=lambda: now)

    waiting = (session.query(Conversation)
               .filter(Conversation.status == "active", Conversation.assigned_to == "bot",
                       Conversation.silenced.is_(False), Conversation.final_outcome.is_(None))
               .all())
    acted = 0
    for convo in waiting:
        last_bot = as_utc(session.query(func.max(Message.created_at))
                        .filter_by(conversation_id=convo.id, sender="bot").scalar())
        last_customer = as_utc(convo.last_customer_message_at)
        if last_bot is None or (last_customer and last_customer >= last_bot):
            continue  # nothing sent yet, or the customer spoke last: we are not waiting on them
        wait = reminder_after if convo.reminder_sent_at is None else ops_after
        if now - last_bot >= wait:
            brain.on_silence(convo)
            acted += 1
    return acted


def _reminder_tick() -> None:
    try:
        with SessionLocal() as session:
            run_reminders(session, datetime.now(timezone.utc))
    except Exception:  # one bad pass must not stop the next one
        log.exception("Reminder job failed")


_poller_client: TmsClient | None = None


def _poll_tick() -> None:
    """One poller run with OUR key. Nobody waits on it, so it gets a long time budget; it still
    shares the rate limiter with every other call on that key (C1)."""
    global _poller_client
    if _poller_client is None:
        _poller_client = TmsClient(budget_seconds=600)
    try:
        with SessionLocal() as session:
            # The opening message comes from templates; the model is only used for replies.
            brain = ConversationBrain(session, _poller_client, StubLanguageModel())
            poll_once(session, brain, settings.tms_api_key.get_secret_value())
    except Exception:
        log.exception("Poller run failed; the next run tries again")


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="UTC")
    # coalesce + max_instances=1: if a pass runs long, passes never pile up or overlap.
    scheduler.add_job(_reminder_tick, "interval", seconds=REMINDER_CHECK_SECONDS,
                      max_instances=1, coalesce=True, id="reminders")
    if settings.poller_enabled and settings.tms_api_key.get_secret_value():
        scheduler.add_job(_poll_tick, "interval", minutes=settings.poll_every_min, max_instances=1,
                          coalesce=True, id="poller", next_run_time=datetime.now(timezone.utc))
    scheduler.start()
    log.info("Background jobs started: reminders every %d seconds; poller %s", REMINDER_CHECK_SECONDS,
             f"every {settings.poll_every_min:g} minutes" if settings.poller_enabled else "off")
    return scheduler
