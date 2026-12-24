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
