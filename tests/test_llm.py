from app.llm import OUTCOMES, StubLanguageModel, Understanding


def test_good_json_is_kept():
    u = Understanding.from_json({"language": "hinglish", "intent": "reattempt",
                                 "details": {"day_offset": 1, "slot": "evening"},
                                 "draft_reply": "Kal shaam ko bhej denge."})
    assert (u.language, u.intent, u.details) == ("hinglish", "reattempt", {"day_offset": 1, "slot": "evening"})


def test_nonsense_from_the_model_is_dropped():
    u = Understanding.from_json({"language": "french", "intent": "give_refund", "confirmation": "maybe",
                                 "details": {"day_offset": "tomorrow", "slot": "night", "pincode": "  ",
                                             "discount": "50%"}})
    assert u.language == "en"
    assert u.intent == "redirect"  # an unknown intent never becomes an action
    assert u.confirmation is None
    assert u.details == {}  # bad day, bad slot, empty pincode and unknown fields all dropped


def test_address_fields_and_tokens_pass_through():
    u = Understanding.from_json({"intent": "address_update",
                                 "details": {"line1": "Flat <NUM_1>, Sunrise", "landmark": "Near Mall",
                                             "pincode": "<PIN_1>"}})
    assert u.details == {"line1": "Flat <NUM_1>, Sunrise", "landmark": "Near Mall", "pincode": "<PIN_1>"}


def test_stub_answers_known_messages_and_records_calls():
    stub = StubLanguageModel({"kal shaam": {"language": "hinglish", "intent": "reattempt",
                                             "details": {"day_offset": 1, "slot": "evening"}}})
    assert stub.understand("kal shaam", {"state": "understanding"}).intent == "reattempt"
    assert stub.understand("who won the match?", {}).intent == "redirect"
    assert [c[0] for c in stub.calls] == ["kal shaam", "who won the match?"]


def test_nine_outcomes():
    assert len(OUTCOMES) == 9
