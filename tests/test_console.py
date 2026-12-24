"""The ops console: sign-in first; the list, conversation view and metrics are added below."""
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app import auth
from app.config import settings
from app.main import app


@pytest.fixture(autouse=True)
def desk_settings(monkeypatch):
    monkeypatch.setattr(settings, "ops_users", SecretStr("asha:pass-asha, ravi:pass-ravi, bad entry"))
    monkeypatch.setattr(settings, "key_encryption_secret", SecretStr(Fernet.generate_key().decode()))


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


def test_pages_redirect_to_sign_in_until_signed_in():
    client = TestClient(app, follow_redirects=False)
    r = client.get("/console")
    assert r.status_code == 303 and r.headers["location"] == "/console/login"
    assert "Signed in as asha" in signed_in().get("/console").text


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


def test_sign_out_clears_the_session():
    client = signed_in()
    client.post("/console/api/logout")
    assert TestClient(app, follow_redirects=False, cookies=client.cookies).get("/console").status_code == 303
