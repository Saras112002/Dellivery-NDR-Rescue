"""The poller against the in-memory PretendTms (oldest first, new NDRs at the end, like the real one)."""
from datetime import datetime, timezone

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.orm import Session

from app.config import settings
from app.conversation import ConversationBrain
from app.crypto import fingerprint, hash_phone
from app.db import Base, make_engine
from app.llm import StubLanguageModel
from app.models import Conversation, Event, Message, OptOut, Shipment
from app.poller import PER_PAGE, poll_once
from scripts.pretend_tms import PretendTms, make_ndr

OUR_KEY = "tms_our_sandbox_key"
NOW = datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setattr(settings, "key_encryption_secret", SecretStr(Fernet.generate_key().decode()))


@pytest.fixture
def session():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        yield s


def tms_with(count):
    return PretendTms({f"OLD{i}": make_ndr(f"OLD{i}", "CUSTOMER_NOT_REACHABLE", phone=f"9{i:09d}")
                       for i in range(count)})


def add_new(tms, *awbs):
    for n, awb in enumerate(awbs):
        tms.ndrs[awb] = make_ndr(awb, "ADDRESS_ISSUE", phone=f"8{n:09d}")


def poll(session, tms):
    return poll_once(session, ConversationBrain(session, tms, StubLanguageModel(), now=lambda: NOW), OUR_KEY)


def test_first_run_saves_everything_and_starts_no_chats(session):
    tms = tms_with(120)
    assert poll(session, tms) == {"seeded": 120, "new": 0}
    assert session.query(Shipment).count() == 120 and session.query(Conversation).count() == 0
    assert tms.pages_read == [1, 2, 3]
    assert session.query(Event).filter_by(type="ndr_seen").count() == 120


def test_new_ndrs_get_a_chat_with_an_opening_in_two_calls(session):
    tms = tms_with(120)
    poll(session, tms)
    add_new(tms, "NEW1", "NEW2")
    tms.pages_read.clear()
    assert poll(session, tms) == {"seeded": 0, "new": 2}
    assert tms.pages_read == [1, 3]  # page 1 for the count, then the last page only
    chats = session.query(Conversation).all()
    assert len(chats) == 2
    openings = [m.text for m in session.query(Message).filter_by(sender="bot")]
    assert all("couldn't find your address" in t for t in openings)
    assert tms.writes == []  # the poller never writes


def test_new_ndrs_spanning_pages_are_all_found_oldest_first(session):
    tms = tms_with(PER_PAGE)  # exactly one full page
    poll(session, tms)
    add_new(tms, *[f"NEW{i}" for i in range(PER_PAGE + 5)])  # fills page 2, spills onto page 3
    tms.pages_read.clear()
    assert poll(session, tms)["new"] == PER_PAGE + 5
    assert tms.pages_read == [1, 3, 2]
    chats = session.query(Conversation).order_by(Conversation.created_at).all()
    awbs = [session.get(Shipment, c.shipment_id).awb for c in chats]
    assert awbs[0] == "NEW0" and awbs[-1] == f"NEW{PER_PAGE + 4}"


def test_nothing_new_means_no_chats(session):
    tms = tms_with(60)
    poll(session, tms)
    tms.pages_read.clear()
    assert poll(session, tms) == {"seeded": 0, "new": 0}
    assert tms.pages_read == [1, 2]


def test_closed_ndrs_dropping_out_do_not_hide_new_ones(session):
    tms = tms_with(100)
    poll(session, tms)
    for i in range(10):  # ten old ones closed: the list shrinks, page positions shift
        del tms.ndrs[f"OLD{i}"]
    add_new(tms, "NEW1")
    assert poll(session, tms)["new"] == 1


def test_an_opted_out_customer_gets_no_opening(session):
    tms = tms_with(5)
    poll(session, tms)
    add_new(tms, "NEW1")
    # This customer said STOP on an earlier parcel (opt-outs are remembered per key and phone).
    session.add(OptOut(tenant_ref=fingerprint(OUR_KEY), awb="OLD",
                       phone_hash=hash_phone(tms.ndrs["NEW1"]["customer"]["phone"])))
    session.commit()
    poll(session, tms)
    convo = session.query(Conversation).one()
    assert convo.silenced and session.query(Message).count() == 0
