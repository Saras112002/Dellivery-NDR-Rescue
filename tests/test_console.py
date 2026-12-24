"""The ops console: sign-in first; the list, conversation view and metrics are added below."""
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr

from sqlalchemy.orm import sessionmaker

from app import auth, deps
from app.config import settings
from app.db import Base, make_engine
from app.main import app
from app.models import Conversation, Shipment


@pytest.fixture(autouse=True)
def desk_settings(monkeypatch):
    monkeypatch.setattr(settings, "ops_users", SecretStr("asha:pass-asha, ravi:pass-ravi, bad entry"))
    monkeypatch.setattr(settings, "key_encryption_secret", SecretStr(Fernet.generate_key().decode()))


@pytest.fixture
def db(tmp_path):
    """A temporary database behind every console route; returns its session maker."""
    engine = make_engine(f"sqlite:///{tmp_path / 'console.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def session_override():
        with Session() as s:
            yield s

    app.dependency_overrides = {deps.get_session: session_override}
    yield Session
    app.dependency_overrides = {}
    engine.dispose()


def add_conversation(Session, awb, brand="BrandX", reason="CUSTOMER_NOT_REACHABLE", **fields):
    with Session() as s:
        ship = Shipment(tenant_ref="t1", awb=awb, ndr_id="N", brand=brand, reason_code=reason, attempt_no=1,
                        payment_mode="COD", customer_name="Priya")
        s.add(ship)
        s.flush()
        convo = Conversation(shipment_id=ship.id, **fields)
        s.add(convo)
        s.commit()
        return convo.id


def signed_in(name="asha", password=None):
    client = TestClient(app)
    r = client.post("/console/api/login", json={"name": name, "password": password or f"pass-{name}"})
    assert r.status_code == 200
    return client


# --- Sign-in -------------------------------------------------------------------------------------

def test_desk_users_come_from_the_settings():
    assert auth.desk_users() == {"asha": "pass-asha", "ravi": "pass-ravi"}  # the bad entry is skipped


def test_wrong_password_is_refused():
    r = TestClient(app).post("/console/api/login", json={"name": "asha", "password": "nope"})
    assert r.status_code == 401 and "ops_session" not in r.cookies


def test_pages_redirect_to_sign_in_until_signed_in(db):
    client = TestClient(app, follow_redirects=False)
    r = client.get("/console")
    assert r.status_code == 303 and r.headers["location"] == "/console/login"
    assert "Conversations" in signed_in().get("/console").text


def test_cookie_is_http_only_and_same_site():
    r = TestClient(app).post("/console/api/login", json={"name": "asha", "password": "pass-asha"})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie


def test_forged_or_expired_sessions_are_rejected():
    good = auth.make_session("asha", now=1_000)
    assert auth.read_session(good, now=1_001) == "asha"
    assert auth.read_session(good, now=1_000 + auth.SESSION_SECONDS + 1) is None  # expired
    name, expiry, signature = good.split(".")
    assert auth.read_session(f"ravi.{expiry}.{signature}", now=1_001) is None  # name swapped
    assert auth.read_session(f"asha.{int(expiry) + 99999}.{signature}", now=1_001) is None  # extended
    assert auth.read_session("garbage", now=1_001) is None
    assert auth.read_session(auth.make_session("mallory", now=1_000), now=1_001) is None  # not a desk user


def test_sign_out_clears_the_session(db):
    client = signed_in()
    client.post("/console/api/logout")
    assert TestClient(app, follow_redirects=False, cookies=client.cookies).get("/console").status_code == 303


# --- The list ------------------------------------------------------------------------------------

def test_list_shows_conversations_with_links(db):
    convo_id = add_conversation(db, "AWB-ONE", language="hi", status="ops_queue", ops_reason="unserviceable")
    html = signed_in().get("/console").text
    assert "AWB-ONE" in html and f"/console/conversations/{convo_id}" in html and "unserviceable" in html


@pytest.mark.parametrize("query, shown, hidden", [
    ("status=ops_queue", "AWB-A", "AWB-B"),
    ("reason=ADDRESS_ISSUE", "AWB-B", "AWB-A"),
    ("brand=Plum", "AWB-B", "AWB-A"),
    ("language=ta", "AWB-A", "AWB-B"),
])
def test_list_filters(db, query, shown, hidden):
    add_conversation(db, "AWB-A", brand="boAt", status="ops_queue", language="ta")
    add_conversation(db, "AWB-B", brand="Plum", reason="ADDRESS_ISSUE", status="active", language="en")
    html = signed_in().get(f"/console?{query}").text
    assert shown in html and hidden not in html


def test_filter_menus_offer_the_values_in_the_data(db):
    add_conversation(db, "AWB-A", brand="boAt", language="ta")
    html = signed_in().get("/console").text
    assert '<option value="boAt"' in html and '<option value="ta"' in html


def test_text_from_the_data_is_escaped(db):
    add_conversation(db, "AWB-X", brand="<script>alert(1)</script>")
    html = signed_in().get("/console").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


# --- One conversation: view, takeover, reply, hand back -------------------------------------------

def test_view_shows_details_messages_and_timeline(db):
    convo_id = add_conversation(db, "AWB-V")
    with db() as s:
        from app.models import Event, Message
        convo = s.get(Conversation, convo_id)
        s.add(Message(conversation_id=convo_id, sender="bot", text="Hi Priya, when should we come?"))
        s.add(Event(shipment_id=convo.shipment_id, conversation_id=convo_id, type="ndr_seen", detail={"x": 1}))
        s.commit()
    html = signed_in().get(f"/console/conversations/{convo_id}").text
    assert "AWB-V" in html and "Hi Priya, when should we come?" in html and "ndr_seen" in html
    assert f"/chat/{convo_id}" in html and "Take over" in html


def test_takeover_silences_the_bot_and_the_person_replies(db):
    convo_id = add_conversation(db, "AWB-T", state="understanding")
    asha = signed_in("asha")
    assert asha.post(f"/console/api/conversations/{convo_id}/takeover").json() == {"assigned_to": "asha"}

    customer = TestClient(app)
    assert customer.post(f"/api/chat/{convo_id}/messages", json={"text": "hello?"}).json() == {"messages": []}
    asha.post(f"/console/api/conversations/{convo_id}/reply", json={"text": "Hi, Asha here from Dellivery."})
    seen = customer.get(f"/api/chat/{convo_id}").json()["messages"]
    assert seen[-1] == {"sender": "agent", "text": "Hi, Asha here from Dellivery."}
    with db() as s:
        from app.models import Event
        types = [e.type for e in s.query(Event).filter_by(conversation_id=convo_id)]
    assert "takeover" in types and "agent_message" in types


def test_only_one_person_holds_a_conversation(db):
    convo_id = add_conversation(db, "AWB-T")
    signed_in("asha").post(f"/console/api/conversations/{convo_id}/takeover")
    r = signed_in("ravi").post(f"/console/api/conversations/{convo_id}/takeover")
    assert r.status_code == 409 and "asha" in r.json()["detail"]
    assert signed_in("ravi").post(f"/console/api/conversations/{convo_id}/reply", json={"text": "x"}).status_code == 409


def test_no_reply_to_an_opted_out_customer(db):
    convo_id = add_conversation(db, "AWB-O", status="opted_out", silenced=True)
    asha = signed_in()
    asha.post(f"/console/api/conversations/{convo_id}/takeover")
    r = asha.post(f"/console/api/conversations/{convo_id}/reply", json={"text": "hi"})
    assert r.status_code == 409 and "opted out" in r.json()["detail"]


def test_hand_back_reopens_a_desk_chat_and_the_bot_answers_again(db):
    convo_id = add_conversation(db, "AWB-H", status="ops_queue", ops_reason="unserviceable", state="closed")
    asha = signed_in()
    asha.post(f"/console/api/conversations/{convo_id}/takeover")
    assert asha.post(f"/console/api/conversations/{convo_id}/release").json() == {"assigned_to": "bot",
                                                                                 "status": "active"}
    reply = TestClient(app).post(f"/api/chat/{convo_id}/messages", json={"text": "who won the match?"}).json()
    assert len(reply["messages"]) == 1  # the bot is back (the stub steers back to the delivery)


def test_hand_back_never_reopens_an_opted_out_chat(db):
    convo_id = add_conversation(db, "AWB-O", status="opted_out", silenced=True)
    signed_in().post(f"/console/api/conversations/{convo_id}/release")
    with db() as s:
        convo = s.get(Conversation, convo_id)
        assert convo.status == "opted_out" and convo.silenced


def test_actions_need_a_signed_in_user(db):
    convo_id = add_conversation(db, "AWB-T")
    assert TestClient(app).post(f"/console/api/conversations/{convo_id}/takeover").status_code == 401


def test_metrics_page_shows_targets(db):
    add_conversation(db, "AWB-M")
    html = signed_in().get("/console/metrics").text
    assert "Median time to resolve" in html and "under 2 hours" in html and "under Rs 10" in html


# --- Start a chat for a saved failed delivery (B1) -------------------------------------------------

@pytest.fixture
def our_sandbox(db, monkeypatch):
    from scripts.pretend_tms import PretendTms, make_ndr
    monkeypatch.setattr(settings, "tms_api_key", SecretStr("tms_our_key"))
    tms = PretendTms({"DLVS1": make_ndr("DLVS1", "CUSTOMER_NOT_REACHABLE")})
    app.dependency_overrides[deps.get_tms] = lambda: tms
    return tms


def test_start_chat_by_tracking_number(db, our_sandbox):
    asha = signed_in()
    r = asha.post("/console/api/start", json={"awb": "DLVS1"})
    assert r.status_code == 200 and r.json()["existing"] is False
    assert our_sandbox.keys_used == ["tms_our_key"]  # our own key, never a judge's
    view = asha.get(f"/console/conversations/{r.json()['conversation_id']}").text
    assert "couldn&#39;t reach you" in view or "couldn't reach you" in view
    again = asha.post("/console/api/start", json={"awb": "DLVS1"}).json()
    assert again == {"conversation_id": r.json()["conversation_id"], "existing": True}  # no second chat


def test_start_chat_for_an_unknown_tracking_number(db, our_sandbox):
    assert signed_in().post("/console/api/start", json={"awb": "NOPE"}).status_code == 404


def test_start_chat_needs_a_signed_in_user(db, our_sandbox):
    assert TestClient(app).post("/console/api/start", json={"awb": "DLVS1"}).status_code == 401
