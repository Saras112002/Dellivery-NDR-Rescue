"""The reminder job: when it acts. What it says is tested in tests/test_conversation.py."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.config import settings
from app.db import Base, make_engine
from app.jobs import run_reminders
from app.models import Conversation, Message, Shipment

T0 = datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)


@pytest.fixture
def session():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        yield s


def waiting_conversation(session, **fields):
    """A conversation whose opening went out at T0 and has had no reply."""
    ship = Shipment(tenant_ref="t1", awb=f"AWB{session.query(Shipment).count()}", ndr_id="N", brand="BrandX",
                    reason_code="CUSTOMER_NOT_REACHABLE", attempt_no=1, payment_mode="COD")
    session.add(ship)
    session.flush()
    convo = Conversation(shipment_id=ship.id, state="understanding", language="en", **fields)
    session.add(convo)
    session.flush()
    session.add(Message(conversation_id=convo.id, sender="bot", text="opening", created_at=T0))
    session.commit()
    return convo


def bot_messages(session, convo):
    return [m.text for m in session.query(Message).filter_by(conversation_id=convo.id, sender="bot")
            .order_by(Message.id)]


def test_nothing_before_the_reminder_time(session):
    convo = waiting_conversation(session)
    assert run_reminders(session, T0 + timedelta(minutes=29)) == 0
    assert convo.reminder_sent_at is None


def test_one_reminder_then_ops_queue_then_nothing(session):
    convo = waiting_conversation(session)
    t_reminder = T0 + timedelta(minutes=30)
    assert run_reminders(session, t_reminder) == 1
    assert "Just checking in" in bot_messages(session, convo)[-1]
    # The reminder was stamped with the job's clock; date the message the same for the next check.
    session.query(Message).filter_by(conversation_id=convo.id).order_by(Message.id.desc()).first().created_at = t_reminder
    session.commit()

    assert run_reminders(session, t_reminder + timedelta(minutes=29)) == 0  # no second reminder
    assert run_reminders(session, t_reminder + timedelta(minutes=30)) == 1
    assert convo.status == "ops_queue" and convo.ops_reason == "no_reply" and convo.outcome == "no_reply"
    assert run_reminders(session, t_reminder + timedelta(hours=5)) == 0  # never again
    assert len(bot_messages(session, convo)) == 2  # opening + one reminder: no spam


def test_customer_spoke_last_means_no_reminder(session):
    convo = waiting_conversation(session, last_customer_message_at=T0 + timedelta(minutes=1))
    assert run_reminders(session, T0 + timedelta(hours=2)) == 0


def test_timer_counts_from_the_bots_last_message(session):
    convo = waiting_conversation(session, last_customer_message_at=T0 + timedelta(minutes=1))
    session.add(Message(conversation_id=convo.id, sender="bot", text="reply", created_at=T0 + timedelta(minutes=2)))
    session.commit()
    assert run_reminders(session, T0 + timedelta(minutes=31)) == 0
    assert run_reminders(session, T0 + timedelta(minutes=32)) == 1


@pytest.mark.parametrize("fields", [
    {"assigned_to": "ops_asha"},            # a human took over
    {"silenced": True},                     # opted out or closed after abuse
    {"status": "resolved"},                 # already done
    {"status": "ops_queue"},                # the desk has it
    {"final_outcome": "reattempt"},         # a final outcome happened
])
def test_skipped_conversations(session, fields):
    waiting_conversation(session, **fields)
    assert run_reminders(session, T0 + timedelta(hours=3)) == 0


def test_timers_come_from_the_settings(session, monkeypatch):
    monkeypatch.setattr(settings, "reminder_after_min", 1)  # the live demo value
    convo = waiting_conversation(session)
    assert run_reminders(session, T0 + timedelta(seconds=59)) == 0
    assert run_reminders(session, T0 + timedelta(minutes=1)) == 1
    assert convo.reminder_sent_at is not None
