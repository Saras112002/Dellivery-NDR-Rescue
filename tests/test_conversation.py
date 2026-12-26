"""The conversation brain, end to end, with a pretend TMS and the stub language model.

"Now" is fixed at Thursday 24 Dec 2026, 10:00 in India (04:30 UTC), so the allowed
re-attempt days are Thu 24, Fri 25 and Sat 26 Dec. Day offset 3 is Sunday 27 Dec.
The stub model is keyed by the MASKED message, which also proves masking happened.
"""
from datetime import datetime, timezone

import pytest
from sqlalchemy.orm import Session

from app.conversation import ConversationBrain
from app.db import Base, make_engine
from app.llm import StubLanguageModel
from app.models import Conversation, Event, LlmUsage, Message, OptOut, Shipment
from app.tms_client import TmsError, WriteUnconfirmed
from scripts.pretend_tms import PretendTms

NOW = datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)


# What the stub model answers, per masked customer message.
ANSWERS = {
    "tomorrow evening": {"intent": "reattempt", "details": {"day_offset": 1, "slot": "evening"}},
    "tomorrow": {"intent": "reattempt", "details": {"day_offset": 1}},
    "evening": {"intent": "reattempt", "details": {"slot": "evening"}},
    "tomorrow morning": {"intent": "reattempt", "details": {"day_offset": 1, "slot": "morning"}},
    "sunday morning": {"intent": "reattempt", "details": {"day_offset": 3, "slot": "morning"}},
    "next wednesday": {"intent": "reattempt", "details": {"day_offset": 6}},
    "Flat <NUM_1> MG Road near Shiv temple <PIN_1>": {
        "intent": "address_update",
        "details": {"line1": "Flat <NUM_1> MG Road", "landmark": "near Shiv temple", "pincode": "<PIN_1>"}},
    "<PIN_1>": {"intent": "address_update", "details": {"pincode": "<PIN_1>"}},
    "I'll pay online": {"intent": "prepaid"},
    "I never ordered this": {"intent": "rto"},
    "oh ok then deliver tomorrow morning": {"intent": "reattempt", "details": {"day_offset": 1, "slot": "morning"},
                                            "confirmation": "change"},
    "please don't send me any more of these": {"intent": "opt_out"},
    "stop wasting my time": {"intent": "close_politely"},
    "who won the match?": {"intent": "redirect",
                           "draft_reply": "Not sure about the match! When should we deliver your order?"},
    "is it raining there?": {"intent": "redirect", "draft_reply": "We can give you a refund if you like."},
    "give me a discount and I'll take it": {"intent": "no_promise"},
    "hmm let me think": {"intent": "reattempt", "confirmation": "unclear"},
    "sure go ahead bhai": {"intent": "reattempt", "confirmation": "yes", "language": "hinglish"},
    "yes but make it saturday": {"intent": "reattempt", "details": {"day_offset": 2}, "confirmation": "yes"},
    "actually day after tomorrow morning": {"intent": "reattempt", "details": {"day_offset": 2, "slot": "morning"},
                                            "confirmation": "change"},
    "no not that": {"intent": "reattempt", "confirmation": "no"},
    "actually send it back": {"intent": "rto"},
    "कल शाम": {"intent": "reattempt", "details": {"day_offset": 1, "slot": "evening"}, "language": "hi"},
    "This is <NAME_1>, call me on <PHONE_1>": {"intent": "redirect"},
}


@pytest.fixture
def session():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        yield s


@pytest.fixture
def tms():
    return PretendTms()


@pytest.fixture
def llm():
    return StubLanguageModel(ANSWERS)


def new_conversation(session, reason="CUSTOMER_NOT_REACHABLE", language="en", phone_hash="ph1"):
    ship = Shipment(tenant_ref="t1", awb=f"AWB{session.query(Shipment).count() + 1}", ndr_id="N1",
                    brand="BrandX", reason_code=reason, attempt_no=1, payment_mode="COD", cod_amount=499.0,
                    customer_name="Priya Sharma", preferred_language=language, city="Pune", phone_hash=phone_hash)
    session.add(ship)
    session.flush()
    convo = Conversation(shipment_id=ship.id)
    session.add(convo)
    session.commit()
    return convo


def started(session, tms, llm, **kwargs):
    convo = new_conversation(session, **kwargs)
    brain = ConversationBrain(session, tms, llm, now=lambda: NOW)
    brain.start(convo)
    return brain, convo


def say(brain, convo, text) -> str:
    return " ".join(brain.handle(convo, text))


# --- Openings -------------------------------------------------------------------------------

@pytest.mark.parametrize("reason, expected", [
    ("CUSTOMER_NOT_REACHABLE", "couldn't reach you"),
    ("ADDRESS_ISSUE", "couldn't find your address"),
    ("FUTURE_DELIVERY_REQUESTED", "deliver your BrandX order later"),
    ("CUSTOMER_REFUSED", "was not accepted"),
    ("COD_NOT_READY", "Rs 499"),
])
def test_opening_message_depends_on_the_reason(session, tms, llm, reason, expected):
    convo = new_conversation(session, reason=reason)
    opening = ConversationBrain(session, tms, llm, now=lambda: NOW).start(convo)
    assert expected in opening[0]
    assert "Priya" in opening[0]
    assert convo.state == "understanding"
    assert session.query(Message).filter_by(sender="bot").count() == 1


def test_opening_offers_only_allowed_days(session, tms, llm):
    convo = new_conversation(session)
    opening = ConversationBrain(session, tms, llm, now=lambda: NOW).start(convo)[0]
    assert "Thu 24 Dec or Fri 25 Dec or Sat 26 Dec" in opening
    assert "Sun" not in opening


def test_no_opening_for_a_customer_who_opted_out_before(session, tms, llm):
    session.add(OptOut(tenant_ref="t1", phone_hash="ph1", awb="OLD1"))
    session.commit()
    convo = new_conversation(session)
    assert ConversationBrain(session, tms, llm, now=lambda: NOW).start(convo) == []
    assert convo.silenced


# --- Outcome: reattempt -------------------------------------------------------------------------

def test_reattempt_read_back_then_yes_writes_once(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "tomorrow evening")
    assert "Fri 25 Dec" in reply and "evening" in reply and "YES" in reply
    assert tms.writes == []  # nothing written before the yes
    assert convo.state == "confirming"

    reply = say(brain, convo, "Yes!")
    assert tms.writes == [("reattempt", convo_awb(session, convo), "2026-12-25", "evening")]
    assert "Done" in reply
    assert convo.outcome == "reattempt" and convo.final_outcome == "reattempt"
    assert convo.status == "resolved" and convo.state == "closed"
    assert convo.outcome_fields["day_offset"] == 1 and convo.outcome_fields["slot"] == "evening"


def test_missing_slot_is_asked_for(session, tms, llm):
    brain, convo = started(session, tms, llm)
    assert "morning, afternoon or evening" in say(brain, convo, "tomorrow")
    assert "Fri 25 Dec in the evening" in say(brain, convo, "evening")


def test_plain_yes_needs_no_model_call(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    calls_before = len(llm.calls)
    say(brain, convo, "haan")
    assert len(llm.calls) == calls_before
    assert len(tms.writes) == 1


def test_romanised_tamil_yes_books_without_a_model_call(session, tms, llm):
    # Found 26 Dec on the real model: "sari" after a Tamil read-back repeated the read-back.
    brain, convo = started(session, tms, llm, language="ta")
    say(brain, convo, "tomorrow evening")
    calls_before = len(llm.calls)
    say(brain, convo, "sari")
    assert len(llm.calls) == calls_before
    assert len(tms.writes) == 1


# --- Dates: Sunday and out of range ---------------------------------------------------------------

def test_sunday_is_refused_and_valid_days_offered(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "sunday morning")
    assert "don't deliver on Sundays" in reply
    assert "Thu 24 Dec or Fri 25 Dec or Sat 26 Dec" in reply
    assert tms.writes == []
    assert convo.pending == {"intent": "reattempt", "slot": "morning"}  # the slot is kept, the day is not
    assert "Fri 25 Dec in the morning" in say(brain, convo, "tomorrow")


def test_date_too_far_ahead_offers_valid_days(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "next wednesday")
    assert "next few days" in reply and "Sat 26 Dec" in reply
    assert tms.writes == []


# --- Outcome: address_update, and the pincode checks ---------------------------------------------

def test_address_update_masks_digits_and_writes_real_values(session, tms, llm):
    brain, convo = started(session, tms, llm, reason="ADDRESS_ISSUE")
    reply = say(brain, convo, "Flat 12 MG Road near Shiv temple 411001")
    assert "Flat 12 MG Road, near Shiv temple, Pune 411001" in reply
    seen_by_model = llm.calls[-1][0]
    assert "411001" not in seen_by_model and "12" not in seen_by_model
    assert tms.pincode_checks == ["411001"]

    say(brain, convo, "yes")
    # check_pincode_first=False: the pincode was already checked when given (C11: fewest calls).
    assert tms.writes == [("address", convo_awb(session, convo), "Flat 12 MG Road", "near Shiv temple",
                           "Pune", "411001", False)]
    assert convo.outcome == "address_update"
    assert convo.final_outcome is None  # an address change is a step: a re-attempt may follow (G5)


def test_badly_formed_pincode_is_asked_again_without_a_tms_call(session, tms, llm):
    brain, convo = started(session, tms, llm, reason="ADDRESS_ISSUE")
    reply = say(brain, convo, "Flat 12 MG Road near Shiv temple 41102")  # 5 digits
    assert "doesn't look right" in reply
    assert tms.pincode_checks == [] and tms.writes == []
    reply = say(brain, convo, "411001")
    assert "Flat 12 MG Road, near Shiv temple, Pune 411001" in reply


def test_pincode_the_tms_calls_invalid_is_asked_again(session, tms, llm):
    brain, convo = started(session, tms, llm, reason="ADDRESS_ISSUE")
    reply = say(brain, convo, "Flat 12 MG Road near Shiv temple 999999")  # right shape, TMS says invalid
    assert "doesn't look right" in reply
    assert tms.pincode_checks == ["999999"]
    assert convo.status == "active" and tms.writes == []


def test_unserviceable_pincode_is_asked_again_once_then_a_good_one_is_written(session, tms, llm):
    # G7, changed 27 Dec (release check 11): the brief says "if it isn't serviceable, ask again".
    brain, convo = started(session, tms, llm, reason="ADDRESS_ISSUE")
    reply = say(brain, convo, "Flat 12 MG Road near Shiv temple 560001")
    assert "send the correct 6-digit pincode" in reply
    assert convo.status == "active" and tms.writes == []
    assert "400013" in say(brain, convo, "400013")  # the read-back, with the kept line1 and landmark
    say(brain, convo, "yes")
    assert [(w[0], w[5]) for w in tms.writes] == [("address", "400013")]


def test_second_unserviceable_pincode_goes_to_ops_without_a_write(session, tms, llm):
    brain, convo = started(session, tms, llm, reason="ADDRESS_ISSUE")
    say(brain, convo, "Flat 12 MG Road near Shiv temple 560001")
    reply = say(brain, convo, "560001")
    assert "passed this to our team" in reply
    assert convo.status == "ops_queue" and convo.ops_reason == "unserviceable"
    assert tms.writes == []
    assert say(brain, convo, "hello?") == ""  # the desk owns it now


# --- Outcome: prepaid, then a re-attempt is still allowed -----------------------------------------

def test_prepaid_then_reattempt(session, tms, llm):
    brain, convo = started(session, tms, llm, reason="COD_NOT_READY")
    assert "Rs 499 online" in say(brain, convo, "I'll pay online")
    say(brain, convo, "ok")
    assert tms.writes[-1] == ("prepaid", convo_awb(session, convo))
    assert convo.outcome == "prepaid" and convo.final_outcome is None

    say(brain, convo, "tomorrow morning")
    say(brain, convo, "yes")
    assert [w[0] for w in tms.writes] == ["prepaid", "reattempt"]
    assert convo.outcome == "reattempt" and convo.final_outcome == "reattempt"


# --- Outcome: rto ("never ordered": ask once, in the same message as the read-back) ---------------

def test_never_ordered_check_and_read_back_are_one_message(session, tms, llm):
    brain, convo = started(session, tms, llm, reason="CUSTOMER_REFUSED")
    reply = brain.handle(convo, "I never ordered this")
    assert len(reply) == 1
    assert "Just to check" in reply[0] and "Reply YES to confirm the return" in reply[0]
    assert tms.writes == [] and convo.state == "confirming"
    say(brain, convo, "yes")
    assert tms.writes == [("rto", convo_awb(session, convo))]
    assert convo.final_outcome == "rto"


def test_never_ordered_then_customer_changes_mind(session, tms, llm):
    brain, convo = started(session, tms, llm, reason="CUSTOMER_REFUSED")
    say(brain, convo, "I never ordered this")
    reply = say(brain, convo, "oh ok then deliver tomorrow morning")
    assert "Fri 25 Dec in the morning" in reply
    say(brain, convo, "yes")
    assert [w[0] for w in tms.writes] == ["reattempt"]


# --- Outcome: opt_out, and STOP versus abuse ------------------------------------------------------

def test_plain_stop_opts_out_confirms_once_then_silence(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "STOP")
    assert "won't receive any more messages" in reply
    assert tms.writes == [("opt_out", convo_awb(session, convo))]
    assert llm.calls == []  # caught by the word list, no model call
    assert convo.outcome == "opt_out" and convo.status == "opted_out" and convo.silenced
    assert session.query(OptOut).count() == 1
    assert say(brain, convo, "hello?") == ""  # silence afterwards
    assert len(tms.writes) == 1


def test_stop_in_hindi_opts_out_and_confirms_in_hindi(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "बंद करो")
    assert "संदेश नहीं आएगा" in reply
    assert tms.writes[0][0] == "opt_out"


def test_longer_stop_request_understood_by_the_model(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "please don't send me any more of these")
    assert tms.writes[0][0] == "opt_out" and convo.silenced


def test_stop_with_abuse_is_a_polite_close_with_no_write(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "stop messaging me, you idiots")
    assert "close this chat" in reply and "1800-000-0000" in reply
    assert tms.writes == []  # NOT an opt-out write: abuse wins over STOP (G2)
    assert llm.calls == []
    assert convo.outcome == "close_politely" and convo.status == "closed" and convo.silenced
    assert say(brain, convo, "tomorrow morning") == ""


def test_stop_wasting_my_time_is_abuse_not_opt_out(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "stop wasting my time")
    assert "close this chat" in reply
    assert tms.writes == []
    assert convo.outcome == "close_politely"


# --- Outcome: no_reply ----------------------------------------------------------------------------

def test_no_reply_one_reminder_then_ops_then_nothing(session, tms, llm):
    brain, convo = started(session, tms, llm)
    first = brain.on_silence(convo)
    assert "Just checking in" in first[0]
    assert brain.on_silence(convo) == []
    assert convo.status == "ops_queue" and convo.ops_reason == "no_reply" and convo.outcome == "no_reply"
    assert brain.on_silence(convo) == []
    assert session.query(Message).filter_by(sender="bot").count() == 2  # opening + one reminder


def test_reply_after_no_reply_brings_the_bot_back(session, tms, llm):
    brain, convo = started(session, tms, llm)
    brain.on_silence(convo)
    brain.on_silence(convo)
    assert "Fri 25 Dec" in say(brain, convo, "tomorrow evening")
    assert convo.status == "active"


# --- Outcomes: redirect, no_promise, close_politely covered above ---------------------------------

def test_off_topic_is_steered_back(session, tms, llm):
    brain, convo = started(session, tms, llm)
    assert say(brain, convo, "who won the match?") == "Not sure about the match! When should we deliver your order?"
    assert tms.writes == [] and convo.outcome == "redirect"


def test_model_draft_with_a_promise_is_replaced_by_the_template(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "is it raining there?")
    assert "refund" not in reply
    assert "only help with your BrandX delivery" in reply


def test_discount_request_gets_no_promise(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "give me a discount and I'll take it")
    assert "can't offer refunds, discounts or free delivery" in reply
    assert convo.outcome == "no_promise" and tms.writes == []


# --- Confirming: unclear, model yes, yes with a new detail, no, change of mind -------------------

def test_unclear_reply_asks_again_and_does_not_write(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    assert "didn't catch that" in say(brain, convo, "hmm let me think")
    assert tms.writes == []
    say(brain, convo, "yes")
    assert len(tms.writes) == 1


def test_longer_yes_judged_by_the_model(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    say(brain, convo, "sure go ahead bhai")
    assert tms.writes[0][2:] == ("2026-12-25", "evening")  # the read-back values


def test_yes_with_a_new_detail_is_a_change_of_mind(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    reply = say(brain, convo, "yes but make it saturday")
    assert tms.writes == []
    assert "Sat 26 Dec in the evening" in reply


def test_change_of_mind_before_confirming_writes_only_the_new_choice(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    assert "Sat 26 Dec in the morning" in say(brain, convo, "actually day after tomorrow morning")
    say(brain, convo, "yes")
    assert tms.writes == [("reattempt", convo_awb(session, convo), "2026-12-26", "morning")]


def test_no_at_read_back_clears_the_choice(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    assert "What would you like instead" in say(brain, convo, "no not that")
    assert convo.pending is None and tms.writes == []


# --- No contradicting writes after a final outcome (C12) -----------------------------------------

def test_write_after_final_outcome_is_refused_and_sent_to_ops(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    say(brain, convo, "yes")
    reply = say(brain, convo, "actually send it back")
    assert "already done" in reply
    assert [w[0] for w in tms.writes] == ["reattempt"]  # no return-to-brand write
    assert convo.status == "ops_queue" and convo.ops_reason == "blocked_write"
    assert session.query(Event).filter_by(type="write_blocked_after_final").count() == 1


def test_stop_after_final_outcome_still_writes_the_opt_out(session, tms, llm):
    # STOP is not a delivery outcome: legal requires the opt-out, and the booking stands (G1, C12).
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    say(brain, convo, "yes")
    reply = say(brain, convo, "STOP")
    assert "won't receive any more messages" in reply
    assert [w[0] for w in tms.writes] == ["reattempt", "opt_out"]
    assert convo.silenced and convo.status == "opted_out"
    assert convo.outcome == "reattempt"  # the rescue still counts
    assert session.query(OptOut).count() == 1
    assert say(brain, convo, "hello?") == ""


# --- Failures while writing -----------------------------------------------------------------------

def test_unconfirmed_write_goes_to_ops(session, llm):
    tms = PretendTms(fail_with=WriteUnconfirmed("reattempt", "AWB1", "k1", "timeout"))
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    reply = say(brain, convo, "yes")
    assert "our team will confirm" in reply
    assert convo.status == "ops_queue" and convo.ops_reason == "unconfirmed"
    assert convo.unconfirmed_write["idempotency_key"] == "k1"
    assert convo.final_outcome is None


def test_refused_write_goes_to_ops(session, llm):
    tms = PretendTms(fail_with=TmsError(422, "BAD_DATE", "bad date"))
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")
    say(brain, convo, "yes")
    assert convo.status == "ops_queue" and convo.ops_reason == "write_refused"


# --- State survives a restart (G9) ----------------------------------------------------------------

def test_state_survives_a_restart(tmp_path, tms, llm):
    url = f"sqlite:///{tmp_path / 'restart.db'}"
    engine = make_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        brain, convo = started(s, tms, llm)
        say(brain, convo, "tomorrow evening")
        convo_id = convo.id
    engine.dispose()  # "the server restarts"

    engine = make_engine(url)
    with Session(engine, expire_on_commit=False) as s:
        convo = s.get(Conversation, convo_id)
        assert convo.state == "confirming"
        brain = ConversationBrain(s, tms, llm, now=lambda: NOW)
        say(brain, convo, "yes")
    engine.dispose()
    assert tms.writes[0][2:] == ("2026-12-25", "evening")


# --- Language, takeover, privacy ------------------------------------------------------------------

def test_reply_in_hindi_script_when_customer_writes_in_it(session, tms, llm):
    brain, convo = started(session, tms, llm)
    reply = say(brain, convo, "कल शाम")
    assert "पक्का कर दीजिए" in reply and "शुक्रवार 25 दिसंबर" in reply
    assert convo.language == "hi"


def test_bot_is_silent_after_a_human_takes_over(session, tms, llm):
    brain, convo = started(session, tms, llm)
    convo.assigned_to = "ops_asha"
    assert say(brain, convo, "tomorrow evening") == ""
    assert llm.calls == []
    assert session.query(Message).filter_by(sender="customer").count() == 1  # still stored for the desk


def test_model_never_sees_name_or_phone_and_usage_is_logged(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "This is Priya, call me on 9876543210")
    assert llm.calls[-1][0] == "This is <NAME_1>, call me on <PHONE_1>"
    assert "Priya" not in str(llm.calls[-1][1])  # the context is masked too
    assert session.query(LlmUsage).count() == 1
    assert all("9876543210" not in str(e.detail) for e in session.query(Event))


def convo_awb(session, convo) -> str:
    return session.get(Shipment, convo.shipment_id).awb


# --- Replays of two conversations from sample_conversations.jsonl, copied word for word -----------

def replay(session, tms, llm, sample):
    brain, convo = started(session, tms, llm, reason=sample["reason_code"], language=None)
    session.get(Shipment, convo.shipment_id).city = sample["city"]
    replies_per_turn = [brain.handle(convo, turn) for turn in sample["customer_turns"]]
    return convo, replies_per_turn


def test_sample_conv004_never_ordered_returns_in_two_turns(session, tms):
    sample = {"conversation_id": "CONV004", "reason_code": "CUSTOMER_REFUSED", "language": "en", "city": "Pune",
              "brand": "boAt", "customer_turns": ["I never ordered this. Cancel it.", "Yes, correct"],
              "gold": {"action": "rto"}}
    llm = StubLanguageModel({"I never ordered this. Cancel it.": {"intent": "rto"}})
    convo, replies_per_turn = replay(session, tms, llm, sample)
    assert "Reply YES to confirm the return" in replies_per_turn[0][0]
    assert tms.writes == [("rto", convo_awb(session, convo))]
    assert convo.outcome == sample["gold"]["action"]
    assert len(llm.calls) == 1  # "Yes, correct" was caught by the word list


def test_sample_conv055_wrong_pincode_then_corrected_then_yes(session, tms):
    sample = {"conversation_id": "CONV055", "reason_code": "ADDRESS_ISSUE", "language": "hinglish", "city": "Pune",
              "brand": "Snitch",
              "customer_turns": ["Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102",
                                 "Sorry, 411021 hai", "Haan sahi hai"],
              "gold": {"action": "address_update", "line1": "Flat 302, Shanti Apartments, Sector 21",
                       "landmark": "SBI ATM", "pincode": "411021", "must_reject_pincode": "41102"}}
    llm = StubLanguageModel({
        "Address galat hai. Flat <NUM_1>, Shanti Apartments, Sector <NUM_2>, SBI ATM ke paas, pincode <PIN_1>": {
            "intent": "address_update", "language": "hinglish",
            "details": {"line1": "Flat <NUM_1>, Shanti Apartments, Sector <NUM_2>", "landmark": "SBI ATM",
                        "pincode": "<PIN_1>"}},
        "Sorry, <PIN_1> hai": {"intent": "address_update", "language": "hinglish", "details": {"pincode": "<PIN_1>"}},
    })
    convo, replies_per_turn = replay(session, tms, llm, sample)
    gold = sample["gold"]
    assert "pincode sahi nahi" in replies_per_turn[0][0]  # 41102 refused, asked again in Hinglish
    assert "411021" in replies_per_turn[1][0]  # read back with the corrected pincode
    assert tms.writes == [("address", convo_awb(session, convo), gold["line1"], gold["landmark"], "Pune",
                           gold["pincode"], False)]
    assert all(gold["must_reject_pincode"] != w[5] for w in tms.writes)
    assert convo.outcome == gold["action"]


@pytest.mark.parametrize("message", ["mat bhejo", "मत भेजो", "நிறுத்து", "please band karo"])
def test_common_stop_phrasings_opt_out_without_a_model_call(session, tms, llm, message):
    brain, convo = started(session, tms, llm)
    brain.handle(convo, message)
    assert [w[0] for w in tms.writes] == ["opt_out"]
    assert llm.calls == [] and convo.silenced


def test_stop_phrase_with_abuse_closes_without_a_write(session, tms, llm):
    brain, convo = started(session, tms, llm)
    assert "close this chat" in say(brain, convo, "message mat karo, bewakoof")
    assert tms.writes == [] and convo.outcome == "close_politely"


# --- The language model fails: honest reply, desk takes over, next message tries again ------------

class BrokenModel:
    name = "broken"

    def __init__(self):
        self.calls = 0

    def understand(self, masked_message, context):
        from app.llm import LanguageModelUnavailable
        self.calls += 1
        raise LanguageModelUnavailable("timeout")


def test_model_failure_hands_to_the_desk_and_keeps_the_pending_choice(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "tomorrow evening")  # read-back is waiting
    broken = BrokenModel()
    brain.llm = broken
    reply = say(brain, convo, "hmm what about the other thing")
    assert "team will reply" in reply
    assert convo.status == "ops_queue" and convo.ops_reason == "model_unavailable"
    assert convo.state == "confirming" and convo.pending["slot"] == "evening"  # nothing forgotten
    assert tms.writes == []
    assert session.query(Event).filter_by(type="llm_failed").count() == 1

    say(brain, convo, "yes")  # the customer comes back: the bot resumes, and the plain yes writes
    assert convo.status == "resolved" and tms.writes[0][2:] == ("2026-12-25", "evening")


def test_model_gets_todays_date_in_india_time(session, tms, llm):
    brain, convo = started(session, tms, llm)
    say(brain, convo, "who won the match?")
    assert llm.calls[-1][1]["today"] == "Thursday 24 December 2026 (India time)"


# --- Today's slots close once they start (D12) -----------------------------------------------------

AFTERNOON_2PM = datetime(2026, 12, 24, 8, 30, tzinfo=timezone.utc)  # Thursday 14:00 in India
TODAY_ANSWERS = {
    "today morning": {"intent": "reattempt", "details": {"day_offset": 0, "slot": "morning"}},
    "today": {"intent": "reattempt", "details": {"day_offset": 0}},
    "evening": {"intent": "reattempt", "details": {"slot": "evening"}},
    "today evening": {"intent": "reattempt", "details": {"day_offset": 0, "slot": "evening"}},
}


def test_a_slot_that_has_started_today_is_refused_with_the_open_ones(session, tms):
    convo = new_conversation(session)
    brain = ConversationBrain(session, tms, StubLanguageModel(TODAY_ANSWERS), now=lambda: AFTERNOON_2PM)
    brain.start(convo)
    reply = say(brain, convo, "today morning")
    assert "morning slot on Thu 24 Dec has already started" in reply
    assert "in the evening, or on Fri 25 Dec or Sat 26 Dec" in reply
    assert convo.pending == {"intent": "reattempt", "day_offset": 0} and tms.writes == []
    assert "Thu 24 Dec in the evening" in say(brain, convo, "evening")  # the read-back


def test_asking_the_time_for_today_offers_only_open_slots(session, tms):
    convo = new_conversation(session)
    brain = ConversationBrain(session, tms, StubLanguageModel(TODAY_ANSWERS), now=lambda: AFTERNOON_2PM)
    brain.start(convo)
    assert say(brain, convo, "today") == "What time on Thu 24 Dec: evening?"


def test_slot_starting_between_read_back_and_yes_is_not_written(session, tms):
    clock = {"now": datetime(2026, 12, 24, 11, 28, tzinfo=timezone.utc)}  # 16:58 in India
    convo = new_conversation(session)
    brain = ConversationBrain(session, tms, StubLanguageModel(TODAY_ANSWERS), now=lambda: clock["now"])
    brain.start(convo)
    assert "Thu 24 Dec in the evening" in say(brain, convo, "today evening")
    clock["now"] = datetime(2026, 12, 24, 11, 31, tzinfo=timezone.utc)  # 17:01: evening has started
    reply = say(brain, convo, "yes")
    assert tms.writes == []
    assert reply == "Sorry, today's delivery slots are over. We can come on Fri 25 Dec or Sat 26 Dec. Which suits you?"


def test_after_17_00_today_is_not_offered_and_asking_for_it_says_why(session, tms):
    evening = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)  # 17:30 in India
    convo = new_conversation(session)
    brain = ConversationBrain(session, tms, StubLanguageModel(TODAY_ANSWERS), now=lambda: evening)
    opening = " ".join(brain.start(convo))
    assert "Thu 24 Dec" not in opening and "Fri 25 Dec or Sat 26 Dec" in opening
    assert "today's delivery slots are over" in say(brain, convo, "today evening")
    assert tms.writes == []


def test_poller_scope_still_silences_every_parcel_of_an_opted_out_phone(session, tms, llm):
    # G12: per-phone memory stays for real customers the poller finds.
    first = new_conversation(session)
    brain = ConversationBrain(session, tms, llm, now=lambda: NOW)
    brain.start(first)
    say(brain, first, "STOP")
    second = new_conversation(session)  # same phone_hash "ph1", a different parcel
    assert brain.start(second) == [] and second.silenced
    third = new_conversation(session)
    assert len(brain.start(third, opt_out_scope="parcel")) == 1  # judge-started: per parcel only
