"""The customer's web chat page and its two small JSON routes."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import deps
from app.conversation import ConversationBrain
from app.db import Base, make_engine
from app.llm import StubLanguageModel
from app.main import app
from app.models import Conversation, Shipment
from scripts.pretend_tms import PretendTms

NOW = datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)  # Thursday 10:00 in India


@pytest.fixture
def setup(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'chat.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    tms, llm = PretendTms(), StubLanguageModel()

    def session_override():
        with Session() as s:
            yield s

    app.dependency_overrides = {deps.get_session: session_override, deps.get_tms: lambda: tms,
                                deps.get_language_model: lambda: llm, deps.get_clock: lambda: (lambda: NOW)}
    with Session() as s:
        ship = Shipment(tenant_ref="t1", awb="AWB1", ndr_id="N1", brand="BrandX", attempt_no=1,
                        reason_code="CUSTOMER_NOT_REACHABLE", payment_mode="COD", customer_name="Priya")
        s.add(ship)
        s.flush()
        convo = Conversation(shipment_id=ship.id)
        s.add(convo)
        s.commit()
        ConversationBrain(s, tms, llm, now=lambda: NOW).start(convo)
        convo_id = convo.id
    yield TestClient(app), convo_id, tms, llm, Session
    app.dependency_overrides = {}
    engine.dispose()


def press(client, convo_id, button):
    return client.post(f"/api/chat/{convo_id}/messages", json={"text": button["text"], "choice": button.get("choice")})


def test_page_renders_for_a_known_conversation_only(setup):
    client, convo_id, *_ = setup
    r = client.get(f"/chat/{convo_id}")
    assert r.status_code == 200 and "BrandX order" in r.text and convo_id in r.text
    assert client.get("/chat/not-a-real-id").status_code == 404


def test_state_shows_messages_and_only_allowed_days(setup):
    client, convo_id, *_ = setup
    state = client.get(f"/api/chat/{convo_id}").json()
    assert state["messages"][0]["sender"] == "bot" and "Priya" in state["messages"][0]["text"]
    labels = [b["label"] for b in state["buttons"]]
    assert labels == ["Thu 24 Dec", "Fri 25 Dec", "Sat 26 Dec", "morning", "afternoon", "evening"]


def test_buttons_book_a_delivery_without_any_model_call(setup):
    client, convo_id, tms, llm, _ = setup
    buttons = client.get(f"/api/chat/{convo_id}").json()["buttons"]
    press(client, convo_id, buttons[1])  # Fri 25 Dec
    reply = press(client, convo_id, buttons[5]).json()["messages"][0]["text"]  # evening
    assert "Fri 25 Dec in the evening" in reply

    state = client.get(f"/api/chat/{convo_id}").json()
    assert [b["label"] for b in state["buttons"]] == ["Yes"]  # only a confirmation now
    assert tms.writes == []
    press(client, convo_id, state["buttons"][0])
    assert tms.writes == [("reattempt", "AWB1", "2026-12-25", "evening")]
    assert llm.calls == []
    assert client.get(f"/api/chat/{convo_id}").json()["buttons"] == []  # finished


def test_a_tampered_button_choice_is_ignored(setup):
    client, convo_id, tms, llm, _ = setup
    client.post(f"/api/chat/{convo_id}/messages", json={"text": "x", "choice": {"day_offset": 99, "slot": "night"}})
    assert tms.writes == [] and len(llm.calls) == 1  # treated as plain text, sent to the model


def test_a_sunday_button_choice_is_still_refused(setup):
    client, convo_id, tms, _, _ = setup
    r = client.post(f"/api/chat/{convo_id}/messages", json={"text": "Sun", "choice": {"day_offset": 3}})
    assert "don't deliver on Sundays" in r.json()["messages"][0]["text"]


def test_typed_stop_silences_and_removes_buttons(setup):
    client, convo_id, tms, _, _ = setup
    client.post(f"/api/chat/{convo_id}/messages", json={"text": "STOP"})
    state = client.get(f"/api/chat/{convo_id}").json()
    assert state["buttons"] == [] and tms.writes[0][0] == "opt_out"


def test_empty_message_is_refused(setup):
    client, convo_id, *_ = setup
    assert client.post(f"/api/chat/{convo_id}/messages", json={"text": "  "}).status_code == 422


def test_after_picking_today_only_open_slot_buttons_are_shown(setup):
    # NOW is Thursday 10:00 in India: today's morning has started, so after tapping today
    # only afternoon and evening are offered (D12).
    client, convo_id, *_ = setup
    buttons = client.get(f"/api/chat/{convo_id}").json()["buttons"]
    press(client, convo_id, buttons[0])  # Thu 24 Dec (today)
    labels = [b["label"] for b in client.get(f"/api/chat/{convo_id}").json()["buttons"]]
    assert labels[-2:] == ["afternoon", "evening"] and "morning" not in labels


def test_page_has_the_whatsapp_style_header_and_a_bottom_bar(setup):
    client, convo_id, *_ = setup
    page = client.get(f"/chat/{convo_id}").text
    assert 'class="avatar">B<' in page and "Dellivery · usually replies instantly" in page
    assert 'id="bottom"' in page and 'id="buttons"' in page and "typing" in page


def test_state_gives_a_time_for_every_message_in_indian_time(setup):
    client, convo_id, *_ = setup
    state = client.get(f"/api/chat/{convo_id}").json()
    assert len(state["times"]) == len(state["messages"])
    assert all(len(t) == 5 and t[2] == ":" for t in state["times"])  # "HH:MM"


def chip_labels(client, convo_id):
    return [b["label"] for b in client.get(f"/api/chat/{convo_id}").json()["buttons"]]


def test_after_picking_a_day_only_slot_chips_are_shown(setup):
    client, convo_id, *_ = setup
    buttons = client.get(f"/api/chat/{convo_id}").json()["buttons"]
    press(client, convo_id, buttons[1])  # Fri 25 Dec
    assert chip_labels(client, convo_id) == ["morning", "afternoon", "evening"]


def test_after_picking_a_slot_only_day_chips_are_shown(setup):
    client, convo_id, *_ = setup
    buttons = client.get(f"/api/chat/{convo_id}").json()["buttons"]
    press(client, convo_id, buttons[5])  # evening
    assert chip_labels(client, convo_id) == ["Thu 24 Dec", "Fri 25 Dec", "Sat 26 Dec"]


@pytest.mark.parametrize("language, yes", [("hi", "हाँ"), ("ta", "ஆம்"), ("en", "Yes")])
def test_the_yes_chip_sends_its_own_label_and_it_books(setup, language, yes):
    client, convo_id, tms, llm, Session = setup
    with Session() as s:
        s.get(Conversation, convo_id).language = language
        s.commit()
    buttons = client.get(f"/api/chat/{convo_id}").json()["buttons"]
    press(client, convo_id, buttons[1])  # Fri 25 Dec
    press(client, convo_id, client.get(f"/api/chat/{convo_id}").json()["buttons"][-1])  # evening
    chip = client.get(f"/api/chat/{convo_id}").json()["buttons"]
    assert chip == [{"label": yes, "text": yes}]
    press(client, convo_id, chip[0])
    assert tms.writes == [("reattempt", "AWB1", "2026-12-25", "evening")] and llm.calls == []
    messages = client.get(f"/api/chat/{convo_id}").json()["messages"]
    assert [m["text"] for m in messages if m["sender"] == "customer"][-1] == yes


def test_pepperfry_chat_hides_the_morning_chip(setup):
    client, convo_id, _, _, Session = setup
    with Session() as s:
        s.get(Shipment, s.get(Conversation, convo_id).shipment_id).brand = "Pepperfry"
        s.commit()
    labels = [b["label"] for b in client.get(f"/api/chat/{convo_id}").json()["buttons"]]
    assert labels == ["Thu 24 Dec", "Fri 25 Dec", "Sat 26 Dec", "afternoon", "evening"]
