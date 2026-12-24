"""Client for the courier's TMS. Every call to the TMS goes through this one class.

The API key is passed on every call (not stored in the client), because the poller uses our
key while each judge's conversation uses that judge's key.

Retries (decisions B10 and C3 in docs/decisions.md):
- retried: server errors (500-599), "too many requests" (429), timeouts, dropped connections
- never retried: other 4xx answers such as 401, 404 and 422; they are real answers
- at most 3 tries, 8 seconds per try, and a 25-second budget for the whole call, so a judge's
  request (30 seconds) still has time for our own work

Not here yet (next task): the write methods.
"""
import logging
import random
import time
from collections.abc import Iterator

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


def _parse_retry_after(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:  # the header can also be a date; then we fall back to our own wait
        return None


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

    def _request(self, api_key: str, method: str, path: str, params: dict | None = None) -> dict:
        """Send one request with retries. Returns the JSON body, or raises TmsError (a definite
        answer, never retried) or TmsUnavailable (no answer within the tries or the budget)."""
        key_ref = fingerprint(api_key)
        deadline = self._clock() + self._budget_seconds
        last_problem = "no try made"

        for try_number in range(1, self._max_tries + 1):
            remaining = deadline - self._clock()
            try:
                # Waits for a free slot, including any "429" pause, but never past the budget.
                self._limiter.acquire(key_ref, max_wait=remaining)
            except RateLimitWaitTooLong as wait:
                raise TmsUnavailable(f"rate limit wait of {wait.wait_seconds:.0f} s exceeds the budget",
                                     try_number - 1) from None

            timeout = max(0.1, min(PER_TRY_TIMEOUT_SECONDS, deadline - self._clock()))
            try:
                response = self._http.request(method, path, params=params, timeout=timeout,
                                              headers={"Authorization": f"Bearer {api_key}"})
            except httpx.TimeoutException:
                last_problem = "timeout"
                log.info("TMS %s %s -> timeout (try %d, key %s)", method, path, try_number, key_ref[:8])
            except httpx.TransportError as e:
                last_problem = f"connection problem ({type(e).__name__})"
                log.info("TMS %s %s -> %s (try %d, key %s)", method, path, last_problem, try_number, key_ref[:8])
            else:
                # Log the key's short fingerprint only, never the key or the headers.
                log.info("TMS %s %s -> %s (try %d, key %s)", method, path, response.status_code,
                         try_number, key_ref[:8])
                if response.status_code < 400:
                    return response.json()
                error = TmsError.from_response(response)
                if not _is_retryable(response.status_code):
                    raise error
                last_problem = str(error)
                if response.status_code == 429:
                    # Pause the key for everyone; the next acquire() waits it out.
                    self._limiter.pause(key_ref, error.retry_after or 60)
                    continue

            if try_number == self._max_tries:
                break
            wait = self._backoff(try_number)
            if self._clock() + wait >= deadline:
                break
            self._sleep(wait)

        raise TmsUnavailable(last_problem, try_number)

    def get_ndr_page(self, api_key: str, page: int = 1, status: str = "open", per_page: int = 50) -> dict:
        """One page of the NDR list: {"data": [...], "page", "per_page", "total", "next_page"}.
        The list is oldest first; new NDRs appear at the end (docs/tms-notes.md)."""
        return self._request(api_key, "GET", "/v1/ndr", {"status": status, "page": page, "per_page": per_page})

    def get_shipment(self, api_key: str, awb: str) -> dict:
        """The shipment record: status, next_attempt, address, payment_mode, opted_out, timeline."""
        return self._request(api_key, "GET", f"/v1/shipments/{awb}")

    def check_pincode(self, api_key: str, pincode: str) -> dict:
        """{"pincode", "valid", "serviceable"}. "valid" is only a 6-digit format check."""
        return self._request(api_key, "GET", f"/v1/pincodes/{pincode}")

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
