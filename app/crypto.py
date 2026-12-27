"""Encrypt the judges' TMS API key before storing it, and decrypt it only when calling the TMS.

Why: POST /api/eval/conversations gives us the key, but the later /messages calls do not,
and write-back needs it. Storing it encrypted survives a Render restart without keeping a
plain secret in the database.

Never log the key, the decrypted value, or the encryption secret.
"""
import hashlib
import hmac
import re

from cryptography.fernet import Fernet

from app.config import settings


def fingerprint(api_key: str) -> str:
    """One-way SHA-256 fingerprint of a TMS key: the same key always gives the same text,
    but the key cannot be recovered from it. Used as shipments.tenant_ref, as the rate
    limiter's key, and (first 8 characters) in logs."""
    return hashlib.sha256(api_key.encode()).hexdigest()


def hash_phone(phone: str, secret: str | None = None) -> str:
    """Keyed fingerprint of a phone number, to remember an opt-out without storing the number.
    A plain sha256 would not be enough: there are only about 10 billion phone numbers, so anyone
    could hash them all and match. Keying it with KEY_ENCRYPTION_SECRET stops that.
    Only the last 10 digits count, so "+91 98765 43210" and "9876543210" match."""
    secret = secret if secret is not None else settings.key_encryption_secret.get_secret_value()
    if not secret:
        raise RuntimeError("KEY_ENCRYPTION_SECRET is not set; cannot fingerprint phone numbers.")
    digits = re.sub(r"\D", "", phone or "")[-10:]
    return hmac.new(secret.encode(), digits.encode(), hashlib.sha256).hexdigest()


GENERATE_HINT = ('Generate one with: python -c "from cryptography.fernet import Fernet; '
                 'print(Fernet.generate_key().decode())" and put it in .env as KEY_ENCRYPTION_SECRET=...')


def check_secret(secret: str | None = None) -> None:
    """Called at startup: stop with a clear message if KEY_ENCRYPTION_SECRET is missing or not a
    valid Fernet key, instead of a server error later at sign-in or at the first stored key."""
    secret = secret if secret is not None else settings.key_encryption_secret.get_secret_value()
    if not secret:
        raise RuntimeError(f"KEY_ENCRYPTION_SECRET is empty. {GENERATE_HINT}")
    try:
        Fernet(secret)
    except (ValueError, TypeError):
        raise RuntimeError(f"KEY_ENCRYPTION_SECRET is not a valid Fernet key. {GENERATE_HINT}") from None


def _fernet(secret: str | None = None) -> Fernet:
    secret = secret if secret is not None else settings.key_encryption_secret.get_secret_value()
    if not secret:
        raise RuntimeError("KEY_ENCRYPTION_SECRET is not set; cannot store TMS keys.")
    return Fernet(secret)


def encrypt_key(plain_key: str, secret: str | None = None) -> str:
    """Return the encrypted key as text, ready to save in conversations.tms_key_encrypted."""
    return _fernet(secret).encrypt(plain_key.encode()).decode()


def decrypt_key(encrypted_key: str, secret: str | None = None) -> str:
    """Return the plain key. Call this right before a TMS request and don't keep the result."""
    return _fernet(secret).decrypt(encrypted_key.encode()).decode()
