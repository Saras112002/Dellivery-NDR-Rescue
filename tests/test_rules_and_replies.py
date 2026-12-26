import string
from datetime import date, datetime, timezone

import pytest

from app import replies, rules


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


# --- STOP and abuse (G1, G2) ------------------------------------------------------------------

@pytest.mark.parametrize("message", ["STOP", "stop.", "Please stop", "band karo", "बंद करो", "நிறுத்து", "unsubscribe"])
def test_plain_stop_requests(message):
    assert rules.is_stop_command(message)
    assert not rules.is_abusive(message)


@pytest.mark.parametrize("message", ["stop messaging me, you idiots", "you are useless", "bakwas service",
                                     "बेवकूफ लोग", "முட்டாள்"])
def test_abuse_is_detected(message):
    assert rules.is_abusive(message)


def test_stop_inside_a_longer_message_is_not_a_stop_command():
    # Left to the model: it could be abuse ("stop wasting my time") or a polite opt-out.
    assert not rules.is_stop_command("stop wasting my time")
    assert not rules.is_stop_command("don't stop, deliver tomorrow")


def test_abuse_word_must_be_a_whole_word():
    assert not rules.is_abusive("I live near Foolad Nagar")  # contains "fool" inside a word


# --- Clear yes (G6) ----------------------------------------------------------------------------

@pytest.mark.parametrize("message", ["Yes", "yes!", "OK", "haan", "Haan ji", "theek hai", "sahi hai", "हाँ",
                                     "सही है", "ஆம்", "சரி", "👍", "sari", "Seri", "aama", "aamaa!"])
def test_clear_yes(message):
    assert rules.is_clear_yes(message)


@pytest.mark.parametrize("message", ["yes but make it Friday", "haan kal shaam", "maybe", "hmm", "no", "who is this",
                                     "sari but tuesday", "seri naalai maalai", "aama illa"])
def test_not_a_clear_yes(message):
    assert not rules.is_clear_yes(message)


def test_new_detail_turns_a_yes_into_a_change():
    assert rules.has_new_detail("yes but friday", {})
    assert rules.has_new_detail("haan kal shaam", {})
    assert rules.has_new_detail("ok, flat <NUM_1>", {})
    assert rules.has_new_detail("sure", {"slot": "evening"})  # the model found a detail
    assert not rules.has_new_detail("sure go ahead bhai", {})


# --- Promises -----------------------------------------------------------------------------------

@pytest.mark.parametrize("draft", ["We will give you a refund", "Get 10% discount!", "Free delivery next time",
                                   "आपको छूट मिलेगी", "இலவச டெலிவரி"])
def test_forbidden_promises(draft):
    assert rules.contains_forbidden_promise(draft)


def test_normal_reply_has_no_promise():
    assert not rules.contains_forbidden_promise("We can deliver tomorrow evening.")


# --- Dates --------------------------------------------------------------------------------------

def test_sunday_is_reported_as_sunday():
    now = utc(2026, 12, 24, 4, 30)  # Thursday 24 Dec in India
    assert rules.check_reattempt_date(date(2026, 12, 27), now) == "sunday"
    assert rules.check_reattempt_date(date(2026, 12, 26), now) == "ok"
    assert rules.check_reattempt_date(date(2026, 12, 28), now) == "out_of_range"
    assert rules.check_reattempt_date(date(2026, 12, 23), now) == "out_of_range"


def test_day_offset_uses_indian_time():
    # 20:00 UTC on Sat 26 Dec is already Sun 27 Dec in India; "tomorrow" is Mon 28 Dec.
    assert rules.date_for_offset(1, utc(2026, 12, 26, 20, 0)) == date(2026, 12, 28)


def test_script_language():
    assert rules.script_language("कल शाम को भेजो") == "hi"
    assert rules.script_language("நாளை மாலை") == "ta"
    assert rules.script_language("kal shaam") is None


def test_pincode_format():
    assert rules.pincode_format_ok("400013")
    assert not rules.pincode_format_ok("41102")
    assert not rules.pincode_format_ok("<PIN_1>")


# --- Templates ----------------------------------------------------------------------------------

def test_every_template_exists_in_all_four_languages_with_the_same_fields():
    for key, by_lang in replies.TEXT.items():
        assert set(by_lang) == set(replies.LANGS), key
        fields = {lang: {f for _, f, _, _ in string.Formatter().parse(t) if f} for lang, t in by_lang.items()}
        assert len({frozenset(f) for f in fields.values()}) == 1, f"{key}: {fields}"


def test_no_template_makes_a_forbidden_promise():
    for key, by_lang in replies.TEXT.items():
        if key == "no_promise":
            continue  # it names refunds and discounts only to say we can't offer them
        for lang, t in by_lang.items():
            assert not rules.contains_forbidden_promise(t), (key, lang)


def test_readback_in_hindi():
    msg = replies.text("readback_reattempt", "hi", date=replies.format_date(date(2026, 12, 26), "hi"),
                       slot=replies.slot_name("evening", "hi"))
    assert "शनिवार 26 दिसंबर" in msg and "शाम" in msg


def test_unknown_language_falls_back_to_english():
    assert replies.text("confirm_no", "french") == replies.text("confirm_no", "en")


@pytest.mark.parametrize("message", [
    "band karo", "Please band karo", "message mat karo!", "mat bhejo", "ab mat bhejo bhai",
    "stop bhejna band karo", "STOP please", "मत भेजो।", "अब मैसेज मत भेजो", "कृपया बंद करो",
    "நிறுத்து", "தயவுசெய்து நிறுத்துங்கள்", "மெசேஜ் அனுப்ப வேண்டாம்",
])
def test_common_stop_phrasings_with_filler_words(message):
    assert rules.is_stop_command(message)


@pytest.mark.parametrize("message", [
    "band karo drama, kal deliver karo", "don't stop the delivery", "please deliver tomorrow",
    "mat bhejo kal, parso bhejo", "ji",
])
def test_messages_that_only_contain_stop_words_are_not_stop(message):
    assert not rules.is_stop_command(message)


@pytest.mark.parametrize("message", ["mat bhejo bewakoof", "बंद करो पागल", "stop it you idiots"])
def test_stop_words_with_abuse_are_abuse_first(message):
    # The brain checks is_abusive before is_stop_command, so these close politely with no write.
    assert rules.is_abusive(message)
