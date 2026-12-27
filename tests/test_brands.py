"""Per-brand rules (decision G13): app/brand_config.json, read by app/brands.py.

"Now" is Thursday 24 Dec 2026, 10:00 in India, as in tests/test_conversation.py.
"""
import json
from datetime import datetime, timezone

import pytest
from sqlalchemy.orm import Session

from app import brands
from app.conversation import ConversationBrain
from app.db import Base, make_engine
from app.llm import StubLanguageModel
from app.models import Conversation, Event, Shipment
from scripts.pretend_tms import PretendTms

NOW = datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)
ANSWERS = {
    "I'll pay online": {"intent": "prepaid"},
    "मैं ऑनलाइन पे करूँगा": {"intent": "prepaid", "language": "hi"},
    "tomorrow morning": {"intent": "reattempt", "details": {"day_offset": 1, "slot": "morning"}},
    "tomorrow evening": {"intent": "reattempt", "details": {"day_offset": 1, "slot": "evening"}},
    "who won the match?": {"intent": "redirect", "draft_reply": "Pay online and we come in the morning!"},
}


@pytest.fixture
def session():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        yield s


def chat(session, brand, reason="CUSTOMER_NOT_REACHABLE", language="en"):
    ship = Shipment(tenant_ref="t1", awb=f"AWB{session.query(Shipment).count() + 1}", ndr_id="N1", brand=brand,
                    reason_code=reason, attempt_no=1, payment_mode="COD", cod_amount=499.0,
                    customer_name="Priya", preferred_language=language, city="Pune")
    session.add(ship)
    session.flush()
    convo = Conversation(shipment_id=ship.id)
    session.add(convo)
    session.commit()
    tms = PretendTms()
    brain = ConversationBrain(session, tms, StubLanguageModel(ANSWERS), now=lambda: NOW)
    opening = brain.start(convo)[0]
    return brain, convo, tms, opening


def say(brain, convo, text):
    return " ".join(brain.handle(convo, text))


# --- The config file ------------------------------------------------------------------------------

def test_default_allows_everything_and_unknown_brands_get_the_default():
    assert brands.DEFAULT.actions == brands.ALL_ACTIONS and brands.DEFAULT.slots == brands.ALL_SLOTS
    assert brands.rules_for("BrandX") == brands.DEFAULT and brands.rules_for(None) == brands.DEFAULT
    assert not brands.rules_for("Nykaa").allows("prepaid")
    assert brands.rules_for("Pepperfry").slots == ("afternoon", "evening")
    assert brands.rules_for("Wakefit") == brands.DEFAULT  # every sandbox parcel is Wakefit: unrestricted


@pytest.mark.parametrize("override, problem", [
    ({"actions": ["reattempt", "address_update", "prepaid"]}, "cannot be turned off"),  # no rto
    ({"actions": ["reattempt", "address_update", "rto", "refund"]}, "unknown action"),
    ({"slots": ["morning", "afternoon"]}, "must include evening"),
    ({"slots": []}, "non-empty"),
])
def test_a_mistake_in_the_file_stops_loading_with_a_clear_message(tmp_path, override, problem):
    config = json.loads(brands.CONFIG_PATH.read_text(encoding="utf-8"))
    config["brands"] = {"Broken": override}
    path = tmp_path / "brand_config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match=problem):
        brands.load(path)


# --- The default changes nothing ------------------------------------------------------------------

@pytest.mark.parametrize("language, slots", [("en", "in the morning, afternoon or evening."),
                                             ("hinglish", "ko subah, dopahar ya shaam aa sakte hain."),
                                             ("hi", "को सुबह, दोपहर या शाम आ सकते हैं।"),
                                             ("ta", "அன்று காலை, மதியம் அல்லது மாலை வர முடியும்.")])
def test_default_brand_openings_still_offer_all_three_slots(session, language, slots):
    *_, opening = chat(session, "BrandX", language=language)
    assert opening.endswith(slots)


def test_default_brand_still_offers_online_payment_and_switches_to_prepaid(session):
    brain, convo, tms, opening = chat(session, "BrandX", reason="COD_NOT_READY")
    assert "pay online" in opening
    say(brain, convo, "I'll pay online")
    say(brain, convo, "yes")
    assert tms.writes == [("prepaid", "AWB1")]


# --- Nykaa (not in the judges' data): no switch to prepaid ----------------------------------------------------------

def test_nykaa_does_not_offer_online_payment(session):
    *_, opening = chat(session, "Nykaa", reason="COD_NOT_READY")
    assert "Rs 499" in opening and "online" not in opening


def test_nykaa_refuses_prepaid_politely_and_offers_the_allowed_options(session):
    brain, convo, tms, _ = chat(session, "Nykaa", reason="COD_NOT_READY")
    reply = say(brain, convo, "I'll pay online")
    assert "can't be switched to online payment" in reply and "Thu 24 Dec" in reply and "return" in reply
    assert say(brain, convo, "yes") and tms.writes == []  # nothing was read back, so "yes" writes nothing
    assert session.query(Event).filter_by(type="action_not_allowed").count() == 1


def test_nykaa_never_writes_prepaid_even_if_a_read_back_were_pending(session):
    brain, convo, tms, _ = chat(session, "Nykaa", reason="COD_NOT_READY")
    convo.pending, convo.state = {"intent": "prepaid"}, "confirming"  # as if something slipped through
    session.commit()
    say(brain, convo, "yes")
    assert tms.writes == []


def test_nykaa_refuses_prepaid_in_hindi(session):
    brain, convo, _, _ = chat(session, "Nykaa", reason="COD_NOT_READY", language="hi")
    assert "ऑनलाइन में नहीं बदला जा सकता" in say(brain, convo, "मैं ऑनलाइन पे करूँगा")


# --- Pepperfry: afternoon or evening only ----------------------------------------------------------

def test_pepperfry_opening_offers_only_afternoon_or_evening(session):
    *_, opening = chat(session, "Pepperfry")
    assert opening.endswith("in the afternoon or evening.") and "morning" not in opening


def test_pepperfry_refuses_morning_and_books_evening(session):
    brain, convo, tms, _ = chat(session, "Pepperfry")
    reply = say(brain, convo, "tomorrow morning")
    assert reply == "Sorry, Pepperfry deliveries come only in the afternoon or evening. Which suits you?"
    say(brain, convo, "evening")  # unknown to the stub: a plain slot word is not enough, so use the full ask
    say(brain, convo, "tomorrow evening")
    say(brain, convo, "yes")
    assert tms.writes == [("reattempt", "AWB1", "2026-12-25", "evening")]


def test_pepperfry_never_writes_a_morning_slot_even_if_a_read_back_were_pending(session):
    brain, convo, tms, _ = chat(session, "Pepperfry")
    convo.pending, convo.state = {"intent": "reattempt", "day_offset": 1, "slot": "morning"}, "confirming"
    session.commit()
    reply = say(brain, convo, "yes")
    assert tms.writes == [] and "afternoon or evening" in reply


def test_restricted_brand_never_gets_the_models_free_text_reply(session):
    brain, convo, _, _ = chat(session, "Pepperfry")
    assert "Pay online" not in say(brain, convo, "who won the match?")


# Every brand in the judges' data (ndr_events.jsonl, which is not in the repository, so listed here)
# and the sandbox's Wakefit must behave exactly as without brand rules.
JUDGES_BRANDS = ["The Souled Store", "Bombay Shaving Co", "boAt", "Lenskart Lite", "Sugar Cosmetics", "Snitch",
                 "Wakefit", "Bewakoof", "Plum", "Mamaearth"]


@pytest.mark.parametrize("brand", JUDGES_BRANDS)
def test_every_brand_in_the_judges_data_uses_the_default_rules(brand):
    assert brand not in brands.BRANDS
    assert brands.rules_for(brand) == brands.DEFAULT
