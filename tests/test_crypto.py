import pytest
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from app.config import Settings
from app.crypto import decrypt_key, encrypt_key
from app.db import Base, make_engine
from app.models import Conversation, Shipment

SECRET = Fernet.generate_key().decode()
JUDGE_KEY = "tms_judge_secret_123"


def test_round_trip():
    encrypted = encrypt_key(JUDGE_KEY, SECRET)
    assert encrypted != JUDGE_KEY
    assert JUDGE_KEY not in encrypted
    assert decrypt_key(encrypted, SECRET) == JUDGE_KEY


def test_wrong_secret_cannot_decrypt():
    encrypted = encrypt_key(JUDGE_KEY, SECRET)
    other_secret = Fernet.generate_key().decode()
    with pytest.raises(InvalidToken):
        decrypt_key(encrypted, other_secret)


def test_missing_secret_fails_loudly():
    with pytest.raises(RuntimeError):
        encrypt_key(JUDGE_KEY, "")


def test_conversation_stores_only_the_encrypted_key():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        shipment = Shipment(tenant_ref="t1", awb="AWB1", ndr_id="N1", brand="B",
                            reason_code="COD_NOT_READY", attempt_no=1, payment_mode="COD")
        s.add(shipment)
        s.flush()
        s.add(Conversation(shipment_id=shipment.id, tms_key_encrypted=encrypt_key(JUDGE_KEY, SECRET)))
        s.commit()

        stored = s.query(Conversation).one().tms_key_encrypted
        assert JUDGE_KEY not in stored
        assert decrypt_key(stored, SECRET) == JUDGE_KEY


def test_settings_never_print_secrets():
    s = Settings(tms_api_key="tms_abc", key_encryption_secret=SECRET)
    assert "tms_abc" not in repr(s) and "tms_abc" not in str(s)
    assert SECRET not in repr(s)
    assert s.tms_api_key.get_secret_value() == "tms_abc"


def test_phone_fingerprint_ignores_formatting_and_needs_the_secret():
    from app.crypto import hash_phone
    assert hash_phone("+91 98765 43210", SECRET) == hash_phone("9876543210", SECRET)
    assert hash_phone("9876543210", SECRET) != hash_phone("9876543211", SECRET)
    assert hash_phone("9876543210", SECRET) != hash_phone("9876543210", Fernet.generate_key().decode())
    assert "9876543210" not in hash_phone("9876543210", SECRET)
    with pytest.raises(RuntimeError):
        hash_phone("9876543210", "")


# --- Startup check of KEY_ENCRYPTION_SECRET (F11) -----------------------------------------------

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr


@pytest.mark.parametrize("bad, problem", [("", "is empty"), ("not-a-fernet-key", "not a valid Fernet key")])
def test_a_missing_or_invalid_secret_stops_startup_with_how_to_fix_it(monkeypatch, bad, problem):
    from app.config import settings
    from app.main import app
    monkeypatch.setattr(settings, "key_encryption_secret", SecretStr(bad))
    with pytest.raises(RuntimeError) as error:
        with TestClient(app):  # "with" runs the startup code
            pass
    assert problem in str(error.value) and "Fernet.generate_key()" in str(error.value)


def test_a_valid_secret_passes_the_check():
    from cryptography.fernet import Fernet
    from app.crypto import check_secret
    check_secret(Fernet.generate_key().decode())  # no error
