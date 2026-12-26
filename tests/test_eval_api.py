"""The two judges' endpoints, called over HTTP with FastAPI's TestClient.

The database is a temporary SQLite file (the endpoints run in a worker thread, and an in-memory
SQLite database is not shared between threads). The TMS is the in-memory PretendTms.
"""
from datetime import datetime, timezone

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import sessionmaker

from app import deps
from app.config import settings
from app.crypto import decrypt_key, fingerprint
from app.db import Base, make_engine
from app.llm import StubLanguageModel
from app.main import app
from app.models import Conversation, Event, Message, Shipment
from scripts.pretend_tms import PretendTms, make_ndr

JUDGE_KEY = "tms_judge_key_abc"
NOW = datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)  # Thursday 10:00 in India


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "eval_hooks_enabled", True)
    monkeypatch.setattr(settings, "key_encryption_secret", SecretStr(Fernet.generate_key().decode()))
    engine = make_engine(f"sqlite:///{tmp_path / 'eval.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def session_override():
        with Session() as s:
            yield s

    tms = PretendTms({"AWB1": make_ndr("AWB1", "CUSTOMER_NOT_REACHABLE"),
                      "AWB2": make_ndr("AWB2", "CUSTOMER_REFUSED", language="hi")})
    llm = StubLanguageModel({
        "tomorrow evening": {"intent": "reattempt", "details": {"day_offset": 1, "slot": "evening"}}})
    app.dependency_overrides = {
        deps.get_session: session_override,
        deps.get_tms: lambda: tms,
        deps.get_language_model: lambda: llm,
        deps.get_clock: lambda: (lambda: NOW),
    }
    yield TestClient(app), tms, Session
    app.dependency_overrides = {}
    engine.dispose()


def start(client, awb="AWB1", key=JUDGE_KEY):
    return client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})


def send(client, convo_id, text):
    return client.post(f"/api/eval/conversations/{convo_id}/messages", json={"text": text})


def test_endpoints_are_hidden_unless_enabled(setup, monkeypatch):
    client, _, _ = setup
    monkeypatch.setattr(settings, "eval_hooks_enabled", False)
    assert start(client).status_code == 404
    assert send(client, "x", "hi").status_code == 404


def test_start_returns_the_exact_shape_and_opening(setup):
    client, tms, Session = setup
    r = start(client)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"conversation_id", "messages"}
    assert len(body["messages"]) == 1 and set(body["messages"][0]) == {"text"}
    assert "couldn't reach you" in body["messages"][0]["text"]
    assert tms.keys_used == [JUDGE_KEY]  # the NDR was read with the judges' key

    with Session() as s:
        convo = s.get(Conversation, body["conversation_id"])
        ship = s.get(Shipment, convo.shipment_id)
        assert ship.tenant_ref == fingerprint(JUDGE_KEY) and ship.reason_code == "CUSTOMER_NOT_REACHABLE"
        assert ship.phone_last4 == "2345" and len(ship.phone_hash) == 64  # never the full number
        assert JUDGE_KEY not in convo.tms_key_encrypted  # stored encrypted ...
        assert decrypt_key(convo.tms_key_encrypted) == JUDGE_KEY  # ... and recoverable for write-back


def test_opening_uses_the_ndr_language(setup):
    client, _, _ = setup
    text = start(client, awb="AWB2").json()["messages"][0]["text"]
    assert "नमस्ते" in text


def test_full_conversation_writes_with_the_judges_key(setup):
    client, tms, _ = setup
    convo_id = start(client).json()["conversation_id"]
    r = send(client, convo_id, "tomorrow evening")
    assert set(r.json()) == {"messages"}
    assert "Fri 25 Dec" in r.json()["messages"][0]["text"]
    assert tms.writes == []

    r = send(client, convo_id, "yes")
    # The reply comes back only after the write: it is already in the TMS.
    assert "Done" in r.json()["messages"][0]["text"]
    assert tms.writes == [("reattempt", "AWB1", "2026-12-25", "evening")]
    assert tms.keys_used[-1] == JUDGE_KEY


def test_every_step_is_on_the_timeline_in_order(setup):
    client, _, Session = setup
    convo_id = start(client).json()["conversation_id"]
    send(client, convo_id, "tomorrow evening")
    send(client, convo_id, "yes")
    with Session() as s:
        types = [e.type for e in s.query(Event).filter_by(conversation_id=convo_id).order_by(Event.id)]
        details = " ".join(str(e.detail) for e in s.query(Event))
    assert types == ["ndr_seen", "conversation_started", "message_out",
                     "message_in", "llm_call", "message_out",
                     "message_in", "readback_confirmed", "tms_write_attempt", "tms_write_ok", "message_out"]
    assert JUDGE_KEY not in details and "9000012345" not in details  # no key, no phone number


def test_silence_returns_an_empty_list(setup):
    client, _, _ = setup
    convo_id = start(client).json()["conversation_id"]
    assert len(send(client, convo_id, "STOP").json()["messages"]) == 1
    assert send(client, convo_id, "hello?").json() == {"messages": []}


def test_starting_twice_reuses_the_shipment(setup):
    client, _, Session = setup
    first, second = start(client).json(), start(client).json()
    assert first["conversation_id"] != second["conversation_id"]
    with Session() as s:
        assert s.query(Shipment).count() == 1 and s.query(Conversation).count() == 2


def test_unknown_awb_and_unknown_conversation_are_404(setup):
    client, _, _ = setup
    assert start(client, awb="NOPE").status_code == 404
    assert send(client, "no-such-id", "hi").status_code == 404


def test_bad_key_is_401_and_never_echoed(setup):
    client, _, _ = setup
    r = start(client, key="tms_bad_key")
    assert r.status_code == 401
    assert "tms_bad_key" not in r.text


def test_empty_message_is_refused_and_never_reaches_the_brain(setup):
    # Release check 18, found live: an empty message made the model invent "tomorrow morning".
    client, tms, Session = setup
    convo_id = start(client).json()["conversation_id"]
    for blank in ("", "   ", "\n"):
        r = send(client, convo_id, blank)
        assert r.status_code == 422 and r.json()["detail"] == "Empty message"
    with Session() as s:
        assert s.query(Message).filter_by(conversation_id=convo_id, sender="customer").count() == 0
        assert s.get(Conversation, convo_id).pending is None
    assert tms.writes == []


def test_very_long_message_is_cut_to_1000_characters(setup):
    client, _, Session = setup
    convo_id = start(client).json()["conversation_id"]
    assert send(client, convo_id, "please deliver my parcel. " * 800).status_code == 200
    with Session() as s:
        stored = s.query(Message).filter_by(conversation_id=convo_id, sender="customer").one()
        assert len(stored.text) == 1000


def test_stop_on_one_test_parcel_does_not_silence_another_with_the_same_phone(setup):
    # Release check 12, found live: the sandbox gives every test parcel the same phone, and a STOP
    # remembered per phone silenced every later judge conversation (decision G12).
    client, tms, _ = setup
    first = start(client, awb="AWB1").json()["conversation_id"]
    send(client, first, "STOP")
    assert tms.writes_for("AWB1")[0][0] == "opt_out"
    other = start(client, awb="AWB2").json()  # same phone as AWB1, different parcel
    assert len(other["messages"]) == 1
    again = start(client, awb="AWB1").json()  # the parcel that said STOP stays silent
    assert again["messages"] == []
