"""The console's plain-English words (app/labels.py)."""
from types import SimpleNamespace

from app import labels


def test_unknown_codes_fall_back_to_the_code_itself():
    assert labels.label(labels.REASONS, "ADDRESS_ISSUE") == "Address problem"
    assert labels.label(labels.REASONS, "SOMETHING_NEW") == "SOMETHING_NEW"
    assert labels.label(labels.REASONS, None) == ""


def test_stage_label():
    convo = SimpleNamespace(status="resolved", final_outcome=None, state="understanding")
    assert labels.stage_label(convo) == "Resolved (re-attempt possible)"
    convo = SimpleNamespace(status="active", final_outcome=None, state="understanding")
    assert labels.stage_label(convo) == "Working out what the customer wants"
    convo = SimpleNamespace(status="resolved", final_outcome="reattempt", state="closed")
    assert labels.stage_label(convo) == "Closed"


def test_every_event_type_has_a_sentence_and_odd_details_do_not_crash():
    assert labels.describe_event("stop_requested", {"detected_by": "word"}) == "Customer asked to stop messages"
    assert labels.describe_event("handed_to_ops", {"reason": "no_reply"}) == \
        "Handed to the desk: no reply after the reminder"
    assert labels.describe_event("takeover", {"by": "asha"}) == "asha took over the chat"
    assert labels.describe_event("date_rejected", None).startswith("Asked date refused")
    assert labels.describe_event("brand_new_event", {}) == "Brand new event"


def test_duration_shows_seconds_under_a_minute():
    assert labels.duration(None) == "—"
    assert labels.duration(0.75) == "45 s"
    assert labels.duration(0.0) == "0 s"
    assert labels.duration(1.0) == "1.0 min"
    assert labels.duration(40.25) == "40.2 min"
