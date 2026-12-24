"""The real language model: Gemini Flash through OpenRouter, behind the same `understand()` method
as the stub (app/llm.py). Used automatically once OPENROUTER_API_KEY is set (app/deps.py).

What it sends: the MASKED customer message and masked context only (app/masking.py), plus
provider.data_collection="deny", so OpenRouter only routes to providers that don't keep the data.
What it gets back: one JSON object, checked by Understanding.from_json; code still decides everything.

Failures: each try has a time limit; a timeout, a server error, "too many requests" or a reply that
is not valid JSON gets ONE retry. If that fails too it raises LanguageModelUnavailable, and the
brain hands the chat to the desk (app/conversation.py). Nothing here ever logs the message text.

Cost: OpenRouter returns usage.cost in US dollars; we convert to rupees with USD_TO_INR. If the cost
is missing, it is worked out from the configured prices per million tokens.
"""
import json
import logging
import time

import httpx

from app.config import settings
from app.llm import LanguageModelUnavailable, Understanding

log = logging.getLogger(__name__)

URL = "https://openrouter.ai/api/v1/chat/completions"
TIMEOUT_SECONDS = 8.0
MAX_TRIES = 2  # the first try and one retry
RETRY_PAUSE_SECONDS = 1.0

SYSTEM_PROMPT = """You help a courier company understand a customer's chat message about a failed
cash-on-delivery parcel. Reply with ONE JSON object only, no other text:
{
  "language": "en" | "hinglish" | "hi" | "ta",      the language the customer wrote in
  "intent": one of
     "reattempt"      wants delivery on a day and/or time slot
     "address_update" gives or corrects their address
     "prepaid"        wants to pay online instead of cash
     "rto"            does not want it / never ordered it / asks to return or cancel it
     "opt_out"        asks us to stop messaging them (politely)
     "close_politely" is abusive or insulting
     "no_promise"     asks for a refund, discount, cashback or free delivery
     "redirect"       anything else, including off-topic questions
  "details": {   only what the customer actually said, otherwise leave the key out
     "day_offset": whole number of days from today (today = 0, tomorrow = 1, day after = 2),
     "slot": "morning" | "afternoon" | "evening",
     "line1": house or flat number with building and street,
     "landmark": the nearby landmark only (drop words like "near" or "ke paas"),
     "city": city if given,
     "pincode": pincode if given
  },
  "confirmation": only if the bot's last message asked them to confirm: "yes" | "no" | "change" | "unclear", else null,
  "draft_reply": only for "redirect": one short, friendly sentence in the customer's language that steers
     back to their delivery. Never promise refunds, discounts or free delivery. Otherwise "".
}
Tokens like <NAME_1>, <PHONE_1>, <PIN_1>, <NUM_1> stand for hidden personal details: copy them into
details exactly as written and never guess what they hide."""


def _extract_json(content: str) -> dict:
    """The model's text as a dict. Tolerates a ```json fence around it."""
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[4:] if text.lower().startswith("json") else text
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("the model did not return a JSON object")
    return data


class OpenRouterModel:
    def __init__(self, api_key: str | None = None, model: str | None = None,
                 transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        # transport and sleep are only passed by tests: a faked HTTP response and no real waiting.
        self._api_key = api_key or settings.openrouter_api_key.get_secret_value()
        self.name = model or settings.openrouter_model  # stored on every llm_usage row
        self._http = httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport)
        self._sleep = sleep

    def _body(self, masked_message: str, context: dict) -> dict:
        return {
            "model": self.name,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps({"context": context, "customer_message": masked_message},
                                                       ensure_ascii=False)},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
            "max_tokens": 400,
            "usage": {"include": True},  # ask OpenRouter to return the cost
            "provider": {"data_collection": "deny"},  # only providers that don't store prompts
        }

    def _cost_inr(self, usage: dict) -> float:
        usd = usage.get("cost")
        if usd is None:
            usd = (usage.get("prompt_tokens", 0) * settings.llm_input_usd_per_million
                   + usage.get("completion_tokens", 0) * settings.llm_output_usd_per_million) / 1_000_000
        return round(float(usd) * settings.usd_to_inr, 4)

    def understand(self, masked_message: str, context: dict) -> Understanding:
        problem = "no try made"
        for try_number in range(1, MAX_TRIES + 1):
            try:
                response = self._http.post(URL, json=self._body(masked_message, context),
                                           headers={"Authorization": f"Bearer {self._api_key}"})
                if response.status_code == 429 or response.status_code >= 500:
                    problem = f"HTTP {response.status_code}"
                elif response.status_code >= 400:
                    # A definite refusal (bad key, unknown model): retrying will not help.
                    raise LanguageModelUnavailable(f"HTTP {response.status_code}")
                else:
                    body = response.json()
                    data = _extract_json(body["choices"][0]["message"]["content"])
                    usage = body.get("usage") or {}
                    data["usage"] = {"prompt_tokens": usage.get("prompt_tokens", 0),
                                     "completion_tokens": usage.get("completion_tokens", 0),
                                     "cost_inr": self._cost_inr(usage)}
                    log.info("Model call ok (try %d, %s tokens in, %s out)", try_number,
                             data["usage"]["prompt_tokens"], data["usage"]["completion_tokens"])
                    return Understanding.from_json(data)
            except httpx.TimeoutException:
                problem = "timeout"
            except httpx.TransportError as e:
                problem = f"connection problem ({type(e).__name__})"
            except (ValueError, KeyError, IndexError, TypeError) as e:
                problem = f"unusable reply ({type(e).__name__})"  # never log the reply itself
            log.warning("Model call failed (try %d): %s", try_number, problem)
            if try_number < MAX_TRIES:
                self._sleep(RETRY_PAUSE_SECONDS)
        raise LanguageModelUnavailable(problem)
