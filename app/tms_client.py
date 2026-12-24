"""Client for the courier's TMS. Every call to the TMS goes through this one class.

The API key is passed on every call (not stored in the client), because the poller uses our
key while each judge's conversation uses that judge's key.

Retries (decisions B10 and C3 in docs/decisions.md):
- retried: server errors (500-599), "too many requests" (429), timeouts, dropped connections
- never retried: other 4xx answers such as 401, 404 and 422; they are real answers
- at most 3 tries, 8 seconds per try, and a 25-second budget for the whole call, so a judge's
  request (30 seconds) still has time for our own work

Writes (decisions C4, C5, C11):
- every write carries an Idempotency-Key built from awb + action + conversation + content
- one write per call; the shipment is read only when the write's answer is unclear
  (timeout, server error, 409), and if the change is already there we do not send again
- definite refusals (422 SUNDAY, NOT_SERVICEABLE, ...) are never retried
- still unclear after 3 tries or 25 seconds: WriteUnconfirmed (the caller hands to ops)
The client does not decide WHETHER to write; the conversation rules do (C12).
"""
import hashlib
import json
import logging
import random
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import httpx

from app.config import settings
from app.crypto import fingerprint
from app.rate_limit import RateLimitWaitTooLong, SlidingWindowLimiter, shared_limiter

log = logging.getLogger(__name__)

MAX_PAGES = 100  # safety limit (decision C7): a broken server cannot keep us reading forever
MAX_TRIES = 3
PER_TRY_TIMEOUT_SECONDS = 8.0
BUDGET_SECONDS = 25.0


class TmsError(Exception):
    """The TMS gave a definite error answer. Its error body is {"error": {"code", "message"}}."""

    def __init__(self, status: int, code: str, message: str, retry_after: float | None = None):
        super().__init__(f"TMS {status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after

    @classmethod
    def from_response(cls, response: httpx.Response) -> "TmsError":
        try:
            error = response.json().get("error", {})
        except ValueError:
            error = {}
        return cls(
            status=response.status_code,
            code=error.get("code", "UNKNOWN"),
            message=error.get("message", response.text[:200]),
            retry_after=_parse_retry_after(response.headers.get("Retry-After")),
        )


class TmsUnavailable(Exception):
    """We could not get an answer: every try failed, or the time budget ran out.
    `last_problem` says what went wrong on the last try."""

    def __init__(self, last_problem: str, tries: int):
        super().__init__(f"TMS unavailable after {tries} tries: {last_problem}")
        self.last_problem = last_problem
        self.tries = tries


class WriteUnconfirmed(Exception):
    """A write got no clear answer, and reading the shipment did not show it either.
    It may or may not have applied. Retry later with the SAME idempotency key (decision B4)."""

    def __init__(self, action: str, awb: str, idempotency_key: str, last_problem: str):
        super().__init__(f"{action} on {awb} unconfirmed: {last_problem}")
        self.action = action
        self.awb = awb
        self.idempotency_key = idempotency_key
        self.last_problem = last_problem


class PincodeRejected(Exception):
    """The pincode cannot be used. reason is "invalid" (not 6 digits) or "not_serviceable"
    (a real pincode we don't deliver to), so the bot can reply differently to each."""

    def __init__(self, pincode: str, reason: str):
        super().__init__(f"pincode {pincode} rejected: {reason}")
        self.pincode = pincode
        self.reason = reason


@dataclass
class WriteResult:
    shipment: dict  # the shipment summary after the write
    confirmed_by: str  # "reply" (the write answered OK) or "shipment_check" (we read it back)
    tries: int
    idempotency_key: str


def idempotency_key(awb: str, action: str, conversation_id: str, content: dict) -> str:
    """Same awb + action + conversation + content always gives the same key, even after a restart,
    so a retry is recognised as a repeat. Different content (a changed date or address) gives a
    new key: the TMS silently ignores a reused key with new content (docs/tms-notes.md, C5)."""
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(f"{awb}:{action}:{conversation_id}:{canonical}".encode()).hexdigest()


# How to tell from a shipment record that each write has applied (docs/tms-notes.md).
def _reattempt_applied(date: str, slot: str) -> Callable[[dict], bool]:
    return lambda s: s.get("next_attempt") == {"date": date, "slot": slot}


def _address_applied(line1: str, landmark: str, pincode: str) -> Callable[[dict], bool]:
    def check(s: dict) -> bool:
        a = s.get("address") or {}
        return a.get("line1") == line1 and a.get("landmark") == landmark and a.get("pincode") == pincode
    return check


def _prepaid_applied(s: dict) -> bool:
    return s.get("payment_mode") in ("PREPAID_PENDING", "PREPAID")


def _rto_applied(s: dict) -> bool:
    return s.get("status") == "RTO_CONFIRMED"


def _opt_out_applied(s: dict) -> bool:
    return s.get("opted_out") is True


def _parse_retry_after(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:  # the header can also be a date; then we fall back to our own wait
        return None


def _loggable(path: str) -> str:
    """The path with any pincode hidden: logs never hold address details (CLAUDE.md M6)."""
    return re.sub(r"^/v1/pincodes/.*", "/v1/pincodes/<pincode>", path)


def _is_retryable(status: int) -> bool:
    return status == 429 or status >= 500


class TmsClient:
    def __init__(self, base_url: str | None = None, limiter: SlidingWindowLimiter | None = None,
                 transport: httpx.BaseTransport | None = None,
                 budget_seconds: float = BUDGET_SECONDS, max_tries: int = MAX_TRIES,
                 clock=time.monotonic, sleep=time.sleep, jitter=random.uniform):
        # transport, clock, sleep and jitter are only passed by tests: a pretend TMS, a pretend
        # clock, and no randomness. The poller may pass a longer budget, as nobody waits on it.
        self._http = httpx.Client(base_url=base_url or settings.tms_base_url,
                                  timeout=PER_TRY_TIMEOUT_SECONDS, transport=transport)
        self._limiter = limiter or shared_limiter
        self._budget_seconds = budget_seconds
        self._max_tries = max_tries
        self._clock = clock
        self._sleep = sleep
        self._jitter = jitter

    def _backoff(self, try_number: int) -> float:
        """About 1 second after the first try, 2 after the second, plus a little randomness so
        many callers don't all retry at the same moment."""
        return 2 ** (try_number - 1) + self._jitter(0, 0.5)

    def _send_once(self, api_key: str, method: str, path: str, deadline: float, try_number: int,
                   params: dict | None = None, body: dict | None = None,
                   idempotency_key: str | None = None) -> httpx.Response | str:
        """One try: wait for a rate-limit slot, send, and return the response, or a short text
        describing a network problem ("timeout", "connection problem"). Raises
        RateLimitWaitTooLong if a free slot would come after the deadline."""
        key_ref = fingerprint(api_key)
        # Waits for a free slot, including any "429" pause, but never past the deadline.
        self._limiter.acquire(key_ref, max_wait=deadline - self._clock())

        headers = {"Authorization": f"Bearer {api_key}"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        timeout = max(0.1, min(PER_TRY_TIMEOUT_SECONDS, deadline - self._clock()))
        try:
            response = self._http.request(method, path, params=params, json=body, timeout=timeout,
                                          headers=headers)
        except httpx.TimeoutException:
            outcome = "timeout"
        except httpx.TransportError as e:
            outcome = f"connection problem ({type(e).__name__})"
        else:
            outcome = response
        # Log the key's short fingerprint only: never the key, the headers or the body
        # (an address body holds personal details).
        status = outcome.status_code if isinstance(outcome, httpx.Response) else outcome
        log.info("TMS %s %s -> %s (try %d, key %s)", method, _loggable(path), status, try_number, key_ref[:8])
        if isinstance(outcome, httpx.Response) and outcome.status_code == 429:
            # Pause the key for everyone; the next acquire() waits it out.
            self._limiter.pause(key_ref, TmsError.from_response(outcome).retry_after or 60)
        return outcome

    def _request(self, api_key: str, method: str, path: str, params: dict | None = None,
                 deadline: float | None = None, body: dict | None = None) -> dict:
        """Send a read (or a harmless sandbox call) with retries. Returns the JSON body, or raises
        TmsError (a definite answer, never retried) or TmsUnavailable (no answer within the tries
        or the budget). Real writes use _write(), never this."""
        if deadline is None:
            deadline = self._clock() + self._budget_seconds
        last_problem = "no try made"

        for try_number in range(1, self._max_tries + 1):
            try:
                outcome = self._send_once(api_key, method, path, deadline, try_number, params=params, body=body)
            except RateLimitWaitTooLong as wait:
                raise TmsUnavailable(f"rate limit wait of {wait.wait_seconds:.0f} s exceeds the budget",
                                     try_number - 1) from None

            if isinstance(outcome, str):
                last_problem = outcome
            else:
                if outcome.status_code < 400:
                    return outcome.json()
                error = TmsError.from_response(outcome)
                if not _is_retryable(outcome.status_code):
                    raise error
                last_problem = str(error)
                if outcome.status_code == 429:
                    continue  # the next try's acquire() waits out the server's pause

            if not self._wait_before_retry(try_number, deadline):
                break

        raise TmsUnavailable(last_problem, try_number)

    def _wait_before_retry(self, try_number: int, deadline: float) -> bool:
        """Sleep before the next try. Returns False if there is no next try: the tries are used
        up, or the wait would run past the deadline."""
        if try_number >= self._max_tries:
            return False
        wait = self._backoff(try_number)
        if self._clock() + wait >= deadline:
            return False
        self._sleep(wait)
        return True

    def _write(self, api_key: str, awb: str, action: str, path: str, body: dict, idem_key: str,
               applied: Callable[[dict], bool]) -> WriteResult:
        deadline = self._clock() + self._budget_seconds
        last_problem = "no try made"

        for try_number in range(1, self._max_tries + 1):
            try:
                outcome = self._send_once(api_key, "POST", path, deadline, try_number,
                                          body=body, idempotency_key=idem_key)
            except RateLimitWaitTooLong:
                last_problem = f"{last_problem}; then no rate-limit slot within the budget"
                break

            if isinstance(outcome, httpx.Response):
                if outcome.status_code < 400:
                    return WriteResult(outcome.json(), "reply", try_number, idem_key)
                error = TmsError.from_response(outcome)
                if outcome.status_code == 429:
                    last_problem = str(error)
                    continue  # refused before processing; the next acquire() waits out the pause
                if outcome.status_code != 409 and outcome.status_code < 500:
                    raise error  # a definite refusal, such as 422 SUNDAY: never retried
                last_problem = str(error)  # 409 or server error: unclear
            else:
                last_problem = outcome  # timeout or connection problem: unclear

            # Unclear: the write may have applied with its reply lost. Look before retrying.
            try:
                shipment = self._request(api_key, "GET", f"/v1/shipments/{awb}", deadline=deadline)
            except (TmsError, TmsUnavailable) as e:
                last_problem = f"{last_problem}; shipment check failed ({e})"
            else:
                if applied(shipment):
                    log.info("TMS %s on %s confirmed by reading the shipment (try %d)", action, awb, try_number)
                    return WriteResult(shipment, "shipment_check", try_number, idem_key)

            if not self._wait_before_retry(try_number, deadline):
                break

        raise WriteUnconfirmed(action, awb, idem_key, last_problem)

    def reattempt(self, api_key: str, awb: str, conversation_id: str, date: str, slot: str,
                  note: str = "") -> WriteResult:
        """Book a re-delivery. date is "YYYY-MM-DD"; slot is morning, afternoon or evening.
        The conversation rules check the date first (Indian time, never Sunday)."""
        key = idempotency_key(awb, "reattempt", conversation_id, {"date": date, "slot": slot})
        return self._write(api_key, awb, "reattempt", f"/v1/shipments/{awb}/reattempt",
                           {"date": date, "slot": slot, "note": note}, key, _reattempt_applied(date, slot))

    def update_address(self, api_key: str, awb: str, conversation_id: str, line1: str, landmark: str,
                       city: str, pincode: str, check_pincode_first: bool = True) -> WriteResult:
        """Change the delivery address. Checks the pincode first (decision C6) unless the caller
        already checked it when the customer gave it (decision C11: fewest calls per message).
        The TMS also refuses bad pincodes itself; both cases raise PincodeRejected."""
        if check_pincode_first:
            result = self.check_pincode(api_key, pincode)
            if not result.get("valid"):
                raise PincodeRejected(pincode, "invalid")
            if not result.get("serviceable"):
                raise PincodeRejected(pincode, "not_serviceable")
        content = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        key = idempotency_key(awb, "address", conversation_id, content)
        try:
            return self._write(api_key, awb, "address", f"/v1/shipments/{awb}/address", content, key,
                               _address_applied(line1, landmark, pincode))
        except TmsError as e:
            if e.code == "BAD_PINCODE":
                raise PincodeRejected(pincode, "invalid") from e
            if e.code == "NOT_SERVICEABLE":
                raise PincodeRejected(pincode, "not_serviceable") from e
            raise

    def switch_to_prepaid(self, api_key: str, awb: str, conversation_id: str) -> WriteResult:
        """Switch from cash to prepaid; the TMS sends the payment link itself."""
        key = idempotency_key(awb, "prepaid", conversation_id, {"mode": "prepaid"})
        return self._write(api_key, awb, "prepaid", f"/v1/shipments/{awb}/payment-mode",
                           {"mode": "prepaid"}, key, _prepaid_applied)

    def return_to_brand(self, api_key: str, awb: str, conversation_id: str, reason: str) -> WriteResult:
        """Send the parcel back to the brand (RTO). The reason is not part of the key: one
        conversation can only return a parcel once, whatever words were used."""
        key = idempotency_key(awb, "rto", conversation_id, {})
        return self._write(api_key, awb, "rto", f"/v1/shipments/{awb}/rto", {"reason": reason}, key, _rto_applied)

    def opt_out(self, api_key: str, awb: str, conversation_id: str) -> WriteResult:
        """The customer said STOP: never message them again."""
        key = idempotency_key(awb, "opt_out", conversation_id, {})
        return self._write(api_key, awb, "opt_out", f"/v1/shipments/{awb}/opt-out", {}, key, _opt_out_applied)

    def get_ndr_page(self, api_key: str, page: int = 1, status: str = "open", per_page: int = 50) -> dict:
        """One page of the NDR list: {"data": [...], "page", "per_page", "total", "next_page"}.
        The list is oldest first; new NDRs appear at the end (docs/tms-notes.md)."""
        return self._request(api_key, "GET", "/v1/ndr", {"status": status, "page": page, "per_page": per_page})

    def find_ndr(self, api_key: str, awb: str) -> dict | None:
        """The NDR record for one AWB, or None if the TMS has none. Without a status filter the TMS
        finds it whether open or closed, so this is always one call (docs/tms-notes.md)."""
        page = self._request(api_key, "GET", "/v1/ndr", {"awb": awb})
        matches = [ndr for ndr in page.get("data", []) if ndr.get("awb") == awb]
        return matches[0] if matches else None

    def get_shipment(self, api_key: str, awb: str) -> dict:
        """The shipment record: status, next_attempt, address, payment_mode, opted_out, timeline."""
        return self._request(api_key, "GET", f"/v1/shipments/{awb}")

    def check_pincode(self, api_key: str, pincode: str) -> dict:
        """{"pincode", "valid", "serviceable"}. "valid" is only a 6-digit format check."""
        return self._request(api_key, "GET", f"/v1/pincodes/{pincode}")

    def create_sandbox_ndr(self, api_key: str, reason_code: str, language: str = "en",
                           customer_name: str = "Test Probe") -> dict:
        """SANDBOX ONLY: create a test NDR and return its record (with its new awb). Retried like a
        read: a lost reply could at worst leave one extra test parcel, which is harmless."""
        return self._request(api_key, "POST", "/v1/sandbox/ndr",
                             body={"reason_code": reason_code, "language": language, "customer_name": customer_name})

    def iter_ndrs(self, api_key: str, status: str = "open", per_page: int = 50,
                  max_pages: int = MAX_PAGES) -> Iterator[dict]:
        """Hand back NDRs one at a time, fetching the next page only when it is needed,
        so a caller can stop early without reading every page."""
        page = 1
        for _ in range(max_pages):
            body = self.get_ndr_page(api_key, page=page, status=status, per_page=per_page)
            yield from body["data"]
            if body.get("next_page") is None:
                return
            page = body["next_page"]
        log.warning("Stopped reading the NDR list after %d pages (safety limit)", max_pages)
