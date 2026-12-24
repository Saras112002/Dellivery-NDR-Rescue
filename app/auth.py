"""Login for the ops console (decision B6): two or three fixed desk users from the settings.

OPS_USERS="asha:password1,ravi:password2". After a correct login the browser gets a signed cookie:
    "<name>.<expiry as unix seconds>.<signature>"
The signature is an HMAC (standard library) of name and expiry, keyed with KEY_ENCRYPTION_SECRET
plus a purpose label, so a cookie cannot be forged or extended without the secret.

Why this is enough against other sites: the cookie is SameSite=Lax and every console action is a
JSON POST, which a page on another site cannot send with our cookie.
"""
import hashlib
import hmac
import re
import time

from fastapi import HTTPException, Request

from app.config import settings

COOKIE_NAME = "ops_session"
SESSION_SECONDS = 12 * 60 * 60  # one working day
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,30}$")


def desk_users() -> dict[str, str]:
    """name -> password, from OPS_USERS. Badly written entries are skipped."""
    users = {}
    for entry in settings.ops_users.get_secret_value().split(","):
        name, _, password = entry.strip().partition(":")
        if _NAME.match(name) and password:
            users[name] = password
    return users


def check_password(name: str, password: str) -> bool:
    expected = desk_users().get(name)
    # compare_digest takes the same time whether the first or the last character is wrong.
    return expected is not None and hmac.compare_digest(expected.encode(), password.encode())


def _signature(payload: str) -> str:
    secret = settings.key_encryption_secret.get_secret_value()
    if not secret:
        raise RuntimeError("KEY_ENCRYPTION_SECRET is not set; cannot sign console logins.")
    return hmac.new(f"console-session:{secret}".encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_session(name: str, now: float | None = None) -> str:
    payload = f"{name}.{int((now or time.time()) + SESSION_SECONDS)}"
    return f"{payload}.{_signature(payload)}"


def read_session(cookie: str | None, now: float | None = None) -> str | None:
    """The desk user's name if the cookie is genuine, unexpired and the user still exists."""
    try:
        name, expiry, signature = (cookie or "").split(".")
        genuine = hmac.compare_digest(signature, _signature(f"{name}.{expiry}"))
        fresh = int(expiry) > (now or time.time())
    except ValueError:
        return None
    return name if genuine and fresh and name in desk_users() else None


def desk_user(request: Request) -> str:
    """Dependency for console JSON routes: the signed-in user, or 401."""
    name = read_session(request.cookies.get(COOKIE_NAME))
    if name is None:
        raise HTTPException(status_code=401, detail="Please sign in")
    return name
