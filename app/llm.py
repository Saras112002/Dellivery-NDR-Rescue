"""The language model's job, and a fake (stub) model for tests.

The model only UNDERSTANDS and PHRASES. It never decides a TMS write (CLAUDE.md core rule):
it returns structured data, and app/conversation.py checks it, reads it back, and writes only
after a clear yes.

Every model plugs in behind one method, `understand()`. The stub below returns fixed answers;
the real one is OpenRouterModel in app/openrouter.py, with the same method.
The message it receives is already MASKED (app/masking.py): names, phones and address
digits are tokens like <NAME_1>, <PHONE_1>, <PIN_1>, <NUM_1>, and must come back unchanged.
"""
from dataclasses import dataclass, field
from typing import Protocol

LANGUAGES = ("en", "hinglish", "hi", "ta")
# The 9 outcome labels (CLAUDE.md), used as the model's intent.
OUTCOMES = ("reattempt", "address_update", "prepaid", "rto", "opt_out",
            "no_reply", "close_politely", "redirect", "no_promise")
SLOTS = ("morning", "afternoon", "evening")
# How the model judges a reply to our read-back (decision G6). None when we were not asking.
CONFIRMATIONS = ("yes", "no", "change", "unclear")
DETAIL_FIELDS = ("day_offset", "slot", "line1", "landmark", "city", "pincode")


@dataclass
class Understanding:
    language: str = "en"
    intent: str = "redirect"
    details: dict = field(default_factory=dict)  # only keys from DETAIL_FIELDS
    confirmation: str | None = None
    draft_reply: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_inr: float = 0.0

    @classmethod
    def from_json(cls, data: dict) -> "Understanding":
        """Turn the model's JSON into an Understanding, dropping anything that is not allowed.
        A model can return nonsense; code never trusts it blindly."""
        language = data.get("language") if data.get("language") in LANGUAGES else "en"
        intent = data.get("intent") if data.get("intent") in OUTCOMES else "redirect"
        confirmation = data.get("confirmation") if data.get("confirmation") in CONFIRMATIONS else None

        details = {}
        raw = data.get("details") or {}
        if isinstance(raw.get("day_offset"), int) and 0 <= raw["day_offset"] <= 14:
            details["day_offset"] = raw["day_offset"]
        if raw.get("slot") in SLOTS:
            details["slot"] = raw["slot"]
        for name in ("line1", "landmark", "city", "pincode"):
            if isinstance(raw.get(name), str) and raw[name].strip():
                details[name] = raw[name].strip()

        usage = data.get("usage") or {}
        return cls(language=language, intent=intent, details=details, confirmation=confirmation,
                   draft_reply=str(data.get("draft_reply") or ""),
                   prompt_tokens=int(usage.get("prompt_tokens", 0)),
                   completion_tokens=int(usage.get("completion_tokens", 0)),
                   cost_inr=float(usage.get("cost_inr", 0.0)))


class LanguageModelUnavailable(Exception):
    """The model gave no usable answer (after its retry). The brain hands the chat to the desk."""

    def __init__(self, problem: str):
        super().__init__(f"Language model unavailable: {problem}")
        self.problem = problem


class LanguageModel(Protocol):
    def understand(self, masked_message: str, context: dict) -> Understanding:
        """masked_message: the customer's message, already masked.
        context: what the model needs to know, also masked: reason_code, state, the pending
        choice being confirmed, the conversation language, the bot's last message."""
        ...


class StubLanguageModel:
    """A fake model for tests: returns a fixed JSON answer for each known (masked) message.
    Unknown messages get `default`, which says "redirect" (steer back to the delivery)."""

    def __init__(self, answers: dict[str, dict] | None = None, default: dict | None = None):
        self.answers = answers or {}
        self.default = default or {"language": "en", "intent": "redirect",
                                   "draft_reply": "I can only help with your delivery. When should we deliver?"}
        self.calls: list[tuple[str, dict]] = []  # what it was asked, so tests can check masking

    def understand(self, masked_message: str, context: dict) -> Understanding:
        self.calls.append((masked_message, context))
        return Understanding.from_json(self.answers.get(masked_message, self.default))
