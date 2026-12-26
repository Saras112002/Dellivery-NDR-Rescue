"""Business rules that live in CODE, not in the language model (CLAUDE.md core rule).

Word lists are deliberately short and boring: they catch the clear cases cheaply and
predictably; anything less clear goes to the model, and code still makes the final call.
"""
import re
import unicodedata
from datetime import date, datetime, timedelta

from app.timeutils import allowed_reattempt_dates, open_slots, today_ist

SUNDAY = 6


# --- Language from the script ---------------------------------------------------------------

def script_language(text: str) -> str | None:
    """'hi' if the message is written in Devanagari, 'ta' if in Tamil script, else None
    (English and Hinglish both use Latin letters; the model tells those apart)."""
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    return None


def normalise(text: str) -> str:
    """Lower case, no punctuation or emoji, single spaces: 'Yes!!' -> 'yes'."""
    text = unicodedata.normalize("NFC", text).lower()
    kept = "".join(ch if ch.isalnum() or ch.isspace() or unicodedata.category(ch).startswith("M") else " "
                   for ch in text)
    return " ".join(kept.split())


# --- STOP (decision G1) -------------------------------------------------------------------------

STOP_PHRASES = {
    # English
    "stop", "stop it", "stop messages", "stop messaging", "stop messaging me", "stop sending",
    "stop sending messages", "stop texting me", "unsubscribe", "opt out", "dont message me", "do not message me",
    "dont text me", "no more messages",
    # Hinglish
    "band karo", "bnd karo", "band kar do", "message band karo", "messages band karo", "msg band karo",
    "message mat karo", "msg mat karo", "mat bhejo", "message mat bhejo", "msg mat bhejo",
    "bhejna band karo", "message bhejna band karo", "stop bhejna band karo",
    # Hindi
    "रुको", "बंद करो", "बंद कर दो", "मत भेजो", "मैसेज मत भेजो", "संदेश मत भेजो", "मैसेज मत करो",
    "मैसेज बंद करो", "संदेश बंद करो", "भेजना बंद करो", "मैसेज भेजना बंद करो",
    # Tamil
    "நிறுத்து", "நிறுத்துங்கள்", "நிறுத்துங்க", "நிறுத்தவும்", "செய்தி வேண்டாம்", "மெசேஜ் வேண்டாம்",
    "அனுப்ப வேண்டாம்", "மெசேஜ் அனுப்ப வேண்டாம்", "செய்தி அனுப்ப வேண்டாம்",
}
# Polite or filler words that don't change a STOP request: "please band karo", "ab mat bhejo".
STOP_FILLER = {"please", "pls", "plz", "kindly", "now", "ji", "bhai", "bhaiya", "ab", "abhi", "yaar",
               "कृपया", "अब", "जी", "ப்ளீஸ்", "தயவுசெய்து", "இனி"}


def is_stop_command(text: str) -> bool:
    """A short, plain STOP request: after dropping filler words, the message must be exactly one of
    the phrases. Exact, not "contains": "don't stop the delivery" must never opt anyone out.
    Longer wordings ("please don't send me any more of these") go to the model.
    Abuse is checked BEFORE this (G2), so "mat bhejo, bewakoof" is a polite close, not an opt-out."""
    words = [w for w in normalise(text).split() if w not in STOP_FILLER]
    return " ".join(words) in STOP_PHRASES


# --- Abuse (decision G2): checked BEFORE stop ------------------------------------------------

ABUSE_WORDS = (
    "idiot", "idiots", "stupid", "fool", "fools", "moron", "nonsense", "useless", "shut up", "bloody",
    "damn", "rubbish", "pathetic", "bakwas", "bewakoof", "bevkoof", "pagal", "gadha", "ullu",
    "बेवकूफ", "पागल", "मूर्ख", "बकवास", "गधे", "முட்டாள்", "மடையன்", "லூசு",
)


def is_abusive(text: str) -> bool:
    lowered = normalise(text)
    words = set(lowered.split())
    for bad in ABUSE_WORDS:
        if (" " in bad and bad in lowered) or bad in words:
            return True
    return False


# --- Clear "yes" (decision G6) ----------------------------------------------------------------

YES_PHRASES = {
    "yes", "yes please", "yeah", "yep", "yup", "ok", "okay", "ok done", "confirm", "confirmed", "correct",
    "right", "sure", "done", "fine", "go ahead", "yes correct", "yes right", "yes confirm", "ok correct",
    "haan", "han", "haa", "ha", "haan ji", "ha ji", "ji haan", "ji", "theek hai", "thik hai", "sahi hai",
    "haan sahi hai", "haan theek hai", "haan correct", "bilkul", "kar do",
    "हाँ", "हां", "हा", "जी", "जी हाँ", "हाँ जी", "ठीक है", "सही है", "हाँ सही है", "बिल्कुल",
    "ஆம்", "ஆமாம்", "சரி", "ஆம் சரி", "ஆமாம் சரி", "சரி தான்", "சரிதான்", "ஓகே", "உறுதி",
    "sari", "seri", "aama", "aamaa",  # Tamil typed in English letters (found 26 Dec: "sari" looped)
}
NO_PHRASES = {"no", "nope", "nahi", "nahin", "na", "नहीं", "ना", "இல்லை", "வேண்டாம்", "not now"}


def is_clear_yes(text: str) -> bool:
    """Only short messages that are exactly a yes phrase. "yes but make it Friday" is NOT a
    clear yes: it goes to the model, and its new detail makes it a change of mind."""
    cleaned = normalise(text)
    return cleaned in YES_PHRASES or text.strip() in ("👍", "👍🏼", "👍🏽", "✅")


def is_clear_no(text: str) -> bool:
    return normalise(text) in NO_PHRASES


# Signs that a message carries a NEW detail (a date, day, slot or address).
DETAIL_WORDS = (
    "today", "tomorrow", "day after", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
    "sunday", "morning", "afternoon", "evening", "night", "aaj", "kal", "parso", "parson", "subah", "dopahar",
    "shaam", "sham", "somvar", "mangalvar", "budhvar", "guruvar", "shukravar", "shanivar", "ravivar",
    "आज", "कल", "परसों", "सुबह", "दोपहर", "शाम", "सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार",
    "शनिवार", "रविवार", "இன்று", "நாளை", "நாளை மறுநாள்", "காலை", "மதியம்", "மாலை", "திங்கள்", "செவ்வாய்",
    "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு",
)


def has_new_detail(masked_text: str, model_details: dict) -> bool:
    """True if the reply holds a date, day, slot or address: then a "yes" is a change of mind."""
    if model_details:
        return True
    lowered = masked_text.lower()
    if re.search(r"\d|<(?:PIN|NUM)_\d+>", lowered):
        return True
    words = set(normalise(masked_text).split())
    return any((" " in w and w in lowered) or w in words for w in DETAIL_WORDS)


# --- Promises we never make (CLAUDE.md: no discount, refund or free delivery) ----------------

FORBIDDEN_PROMISES = (
    "refund", "discount", "free delivery", "free of cost", "free shipping", "cashback", "coupon", "voucher",
    "waive", "compensation", "paisa wapas", "paise wapas", "muft", "free mein", "मुफ्त", "मुफ़्त", "छूट",
    "रिफंड", "पैसे वापस", "இலவச", "தள்ளுபடி", "பணம் திரும்ப",
)


def contains_forbidden_promise(text: str) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in FORBIDDEN_PROMISES)


# --- Dates (Indian time, today to 3 days ahead, never Sunday) ----------------------------------

def date_for_offset(day_offset: int, now: datetime | None = None) -> date:
    return today_ist(now) + timedelta(days=day_offset)


def check_reattempt_date(day: date, now: datetime | None = None) -> str:
    """'ok', 'sunday', 'today_closed' (every slot today has started, D12) or 'out_of_range'.
    The specific reasons come first so the reply can say why."""
    if day.weekday() == SUNDAY:
        return "sunday"
    if day == today_ist(now) and not open_slots(day, now):
        return "today_closed"
    return "ok" if day in allowed_reattempt_dates(now) else "out_of_range"


def slot_still_open(day: date, slot: str, now: datetime | None = None) -> bool:
    """False for a slot that has already started today (decision D12)."""
    return slot in open_slots(day, now)


# --- Pincode format ------------------------------------------------------------------------------

def pincode_format_ok(pincode: str) -> bool:
    return bool(re.fullmatch(r"\d{6}", pincode or ""))
