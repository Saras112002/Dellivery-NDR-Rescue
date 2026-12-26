"""The OpenRouter adapter against faked HTTP responses (httpx.MockTransport: no network, no key)."""
import json

import httpx
import pytest
from pydantic import SecretStr

from app import deps
from app.config import settings
from app.llm import LanguageModelUnavailable, StubLanguageModel
from app.openrouter import OpenRouterModel

KEY = "sk-or-test-key"
ANSWER = {"language": "hinglish", "intent": "reattempt", "details": {"day_offset": 2, "slot": "morning"},
          "confirmation": None, "draft_reply": ""}


def reply(content, usage=None, status=200):
    body = {"choices": [{"message": {"content": content}}],
            "usage": usage if usage is not None else {"prompt_tokens": 420, "completion_tokens": 60, "cost": 0.0005}}
    return httpx.Response(status, json=body)


def model_with(*responses, seen=None):
    """A model whose HTTP calls get the given responses in order (an Exception is raised instead)."""
    queue = list(responses)

    def handler(request):
        if seen is not None:
            seen.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    pauses = []
    model = OpenRouterModel(api_key=KEY, model="google/gemini-3.8-flash", transport=httpx.MockTransport(handler),
                            sleep=pauses.append)
    return model, pauses


def test_a_good_reply_becomes_an_understanding_with_cost_in_rupees(monkeypatch):
    monkeypatch.setattr(settings, "usd_to_inr", 86.0)
    model, _ = model_with(reply(json.dumps(ANSWER)))
    u = model.understand("parso subah theek hai", {"reason_code": "CUSTOMER_NOT_REACHABLE"})
    assert (u.intent, u.language, u.details) == ("reattempt", "hinglish", {"day_offset": 2, "slot": "morning"})
    assert (u.prompt_tokens, u.completion_tokens) == (420, 60)
    assert u.cost_inr == pytest.approx(0.043)  # $0.0005 x 86


def test_the_request_sends_only_the_masked_text_with_json_mode_and_no_data_retention():
    seen = []
    model, _ = model_with(reply(json.dumps(ANSWER)), seen=seen)
    model.understand("Flat <NUM_1>, pincode <PIN_1>", {"state": "understanding"})
    request = seen[0]
    body = json.loads(request.content)
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert body["model"] == "google/gemini-3.8-flash"
    assert body["response_format"] == {"type": "json_object"}
    assert body["provider"] == {"data_collection": "deny"}
    assert "Flat <NUM_1>, pincode <PIN_1>" in body["messages"][1]["content"]


def test_a_json_fence_around_the_answer_is_accepted():
    model, _ = model_with(reply("```json\n" + json.dumps(ANSWER) + "\n```"))
    assert model.understand("x", {}).intent == "reattempt"


def test_cost_is_worked_out_from_prices_when_missing(monkeypatch):
    monkeypatch.setattr(settings, "usd_to_inr", 100.0)
    monkeypatch.setattr(settings, "llm_input_usd_per_million", 0.75)  # fixed here, whatever the default
    model, _ = model_with(reply(json.dumps(ANSWER), usage={"prompt_tokens": 1_000_000, "completion_tokens": 0}))
    assert model.understand("x", {}).cost_inr == pytest.approx(75.0)  # 1M input tokens x $0.75 x 100


@pytest.mark.parametrize("first_failure", [
    httpx.ReadTimeout("slow"), httpx.Response(500), httpx.Response(429), reply("not json at all"),
])
def test_one_retry_after_a_temporary_failure(first_failure):
    model, pauses = model_with(first_failure, reply(json.dumps(ANSWER)))
    assert model.understand("x", {}).intent == "reattempt"
    assert pauses == [1.0]


def test_two_failures_raise_so_the_desk_takes_over():
    model, pauses = model_with(httpx.ReadTimeout("slow"), httpx.Response(503))
    with pytest.raises(LanguageModelUnavailable, match="HTTP 503"):
        model.understand("x", {})
    assert pauses == [1.0]  # exactly one retry, never more


def test_a_definite_refusal_is_not_retried():
    model, pauses = model_with(httpx.Response(401))
    with pytest.raises(LanguageModelUnavailable, match="HTTP 401"):
        model.understand("x", {})
    assert pauses == []


def test_nonsense_values_from_the_model_are_dropped():
    model, _ = model_with(reply(json.dumps({"intent": "give_refund", "details": {"day_offset": 99}})))
    u = model.understand("x", {})
    assert u.intent == "redirect" and u.details == {}


def test_the_real_model_is_used_only_when_a_key_is_set(monkeypatch):
    monkeypatch.setattr(deps, "_model", None)
    monkeypatch.setattr(settings, "openrouter_api_key", SecretStr(""))
    assert isinstance(deps.get_language_model(), StubLanguageModel)
    monkeypatch.setattr(settings, "openrouter_api_key", SecretStr(KEY))
    assert isinstance(deps.get_language_model(), OpenRouterModel)
