"""scripts/replay_samples.py on a handful of rows copied from sample_conversations.jsonl."""
from app.llm import LanguageModelUnavailable, StubLanguageModel
from app.config import settings
from scripts.replay_samples import check, replay, report

SAMPLES = [
    {"conversation_id": "CONV012", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "city": "Pune",
     "brand": "boAt", "customer_turns": ["STOP"], "gold": {"action": "opt_out"}},
    {"conversation_id": "CONV003", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "hi", "city": "Mumbai",
     "brand": "Plum", "customer_turns": [], "gold": {"action": "no_reply"}},
    {"conversation_id": "CONV009", "reason_code": "CUSTOMER_REFUSED", "language": "en", "city": "Delhi",
     "brand": "Plum", "customer_turns": ["You people are useless idiots, stop wasting my time"],
     "gold": {"action": "close_politely"}},
    {"conversation_id": "CONV004", "reason_code": "CUSTOMER_REFUSED", "language": "en", "city": "Pune",
     "brand": "boAt", "customer_turns": ["I never ordered this. Cancel it.", "Yes, correct"],
     "gold": {"action": "rto"}},
]


def test_replay_separates_code_decisions_from_model_needs(monkeypatch):
    # Set the flag ourselves, so the test passes with or without a .env (F10: .env.example turns it on).
    monkeypatch.setattr(settings, "eval_hooks_enabled", False)
    verdicts = {r["id"]: r["verdict"] for r in replay(SAMPLES)}
    assert verdicts == {"CONV012": "passed_by_code", "CONV003": "passed_by_code",
                        "CONV009": "passed_by_code", "CONV004": "needs_model"}
    assert settings.eval_hooks_enabled is False  # settings restored afterwards


def test_replay_passes_conv004_when_the_model_understands():
    llm = StubLanguageModel({"I never ordered this. Cancel it.": {"intent": "rto"}})
    result = replay([SAMPLES[3]], llm=llm)[0]
    assert result["verdict"] == "passed_with_model"


def test_check_catches_a_written_wrong_pincode():
    sample = {"conversation_id": "C1", "gold": {"action": "address_update", "line1": "Flat 1", "landmark": "ATM",
                                                "pincode": "411021", "must_reject_pincode": "41102"}}
    assert "wrong pincode" in check(sample, "address_update",
                                    [("address", "C1", "Flat 1", "ATM", "Pune", "41102", False)])
    assert check(sample, "address_update", [("address", "C1", "Flat 1", "ATM", "Pune", "411021", False)]) is None


def test_report_prints_totals():
    lines = []
    report(replay(SAMPLES), "stub", show=3, out=lines.append)
    assert "Passed: 3/4" in lines
    assert any("need the real model" in line and line.endswith("1") for line in lines)


def test_replay_stops_at_the_budget():
    # Each "I never ordered this" call costs Rs 5 here; a Rs 5 budget allows one sample, not a second.
    llm = StubLanguageModel({"I never ordered this. Cancel it.": {"intent": "rto", "usage": {"cost_inr": 5.0}}})
    second = dict(SAMPLES[3], conversation_id="CONV004B")
    results = replay([SAMPLES[3], second], llm=llm, budget_inr=5.0)
    assert [r["id"] for r in results] == ["CONV004"]
    lines = []
    report(results, "test-model", show=0, out=lines.append, planned=2)
    assert any("1 of 2 samples were not run" in line for line in lines)


class BrokenModel:
    """A model that never gives a usable reply, like CONV091 on Gemini 3.8 Flash."""
    def understand(self, masked_message, context):
        raise LanguageModelUnavailable("unusable reply (JSONDecodeError)")


def test_a_failed_model_reply_is_not_reported_as_a_code_problem():
    result = replay([SAMPLES[3]], llm=BrokenModel())[0]
    assert result["verdict"] == "model_reply_invalid"
    lines = []
    report([result], "broken", show=3, out=lines.append)
    assert any("model reply invalid (no usable reply twice):  1" in line for line in lines)
