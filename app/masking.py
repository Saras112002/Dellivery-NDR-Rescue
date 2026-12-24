"""Hide personal details before any text reaches the language model, and put them back after.

What is hidden (decision G3):
- always: the customer's name -> <NAME_1>, phone numbers -> <PHONE_1>, 6-digit pincodes -> <PIN_1>
- in an address context only: every other number -> <NUM_1>, and 5- or 7-digit numbers
  -> <PIN_1> (most likely a mistyped pincode, which we must still be able to check)
"Address context" means we asked for an address, or the message has address words.
Outside it, numbers like "26th" or "5 baje" stay visible: the model needs them for dates and slots.

The token map lives only in memory for one message. Nothing here is ever logged.
Trade-off (CLAUDE.md): street and landmark WORDS still reach the model; hiding them would
stop it understanding the address.
"""
import re
from dataclasses import dataclass, field

# Every number pattern skips digits right after "_", so the "1" inside a token we already
# made (like <PIN_1>) is never masked again.
# Indian mobile numbers: optional +91 / 91 / 0, then 10 digits starting 6-9, spaces or dashes allowed.
PHONE = re.compile(r"(?<![\d_])(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
PINCODE = re.compile(r"(?<![\d_])\d{6}(?!\d)")
NEAR_PINCODE = re.compile(r"(?<![\d_])(?:\d{5}|\d{7})(?!\d)")
ANY_NUMBER = re.compile(r"(?<![\d_])\d+(?!\d)")
TOKEN = re.compile(r"<(?:NAME|PHONE|PIN|NUM)_\d+>")

ADDRESS_WORDS = (
    "flat", "house", "h.no", "hno", "plot", "floor", "road", "street", "nagar", "sector", "gali",
    "lane", "colony", "apartment", "apartments", "building", "block", "tower", "society", "makaan",
    "makan", "ghar", "pincode", "pin code", "landmark", "near", "opposite", "behind",
    "मकान", "घर", "गली", "फ्लैट", "नगर", "सड़क", "मंज़िल", "पिनकोड", "पास",
    "வீடு", "தெரு", "சாலை", "நகர்", "அருகில்", "பின்கோடு", "மாடி",
)


@dataclass
class Masked:
    text: str
    tokens: dict[str, str] = field(default_factory=dict)  # token -> real value


def looks_like_address(text: str) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in ADDRESS_WORDS)


class _Tokenizer:
    """Gives each distinct real value one token; the same value always gets the same token."""

    def __init__(self):
        self.tokens: dict[str, str] = {}
        self.counts: dict[str, int] = {}

    def token_for(self, kind: str, value: str) -> str:
        for token, real in self.tokens.items():
            if real == value and token.startswith(f"<{kind}_"):
                return token
        self.counts[kind] = self.counts.get(kind, 0) + 1
        token = f"<{kind}_{self.counts[kind]}>"
        self.tokens[token] = value
        return token

    def replace(self, pattern: re.Pattern, kind: str, text: str) -> str:
        return pattern.sub(lambda m: self.token_for(kind, m.group(0)), text)


def mask(text: str, customer_name: str | None = None, address_context: bool = False) -> Masked:
    t = _Tokenizer()
    out = text

    # Name first: the full name, then each part of it with 3 or more letters (e.g. the first name).
    if customer_name:
        parts = [customer_name.strip()] + [p for p in customer_name.split() if len(p) >= 3]
        for part in sorted(set(parts), key=len, reverse=True):
            pattern = re.compile(rf"(?<!\w){re.escape(part)}(?!\w)", re.IGNORECASE)
            out = pattern.sub(lambda m: t.token_for("NAME", m.group(0)), out)

    # Phones before pincodes, so a phone number is never split into a "pincode".
    out = t.replace(PHONE, "PHONE", out)
    out = t.replace(PINCODE, "PIN", out)

    if address_context or looks_like_address(text):
        out = t.replace(NEAR_PINCODE, "PIN", out)
        out = t.replace(ANY_NUMBER, "NUM", out)
    return Masked(out, t.tokens)


def unmask(text: str, tokens: dict[str, str]) -> str:
    """Put the real values back. A token the model invented (not in the map) is left as it is,
    so later checks (e.g. "is this a 6-digit pincode?") fail safely."""
    return TOKEN.sub(lambda m: tokens.get(m.group(0), m.group(0)), text)


def unmask_details(details: dict, tokens: dict[str, str]) -> dict:
    return {k: unmask(v, tokens) if isinstance(v, str) else v for k, v in details.items()}


def has_tokens(text: str) -> bool:
    return bool(TOKEN.search(text))
