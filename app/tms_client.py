"""Client for the courier's TMS. Every call to the TMS goes through this one class.

The API key is passed on every call (not stored in the client), because the poller uses our
key while each judge's conversation uses that judge's key.

Not here yet (next task): retries with backoff, the 25-second budget, and the write methods.
"""
import logging
from collections.abc import Iterator

import httpx

from app.config import settings
from app.crypto import fingerprint
from app.rate_limit import SlidingWindowLimiter, shared_limiter

log = logging.getLogger(__name__)

MAX_PAGES = 100  # safety limit (decision C7): a broken server cannot keep us reading forever


class TmsError(Exception):
    """The TMS answered with an error. Its error body is {"error": {"code", "message"}}."""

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
        retry_after = response.headers.get("Retry-After")
        return cls(
            status=response.status_code,
            code=error.get("code", "UNKNOWN"),
            message=error.get("message", response.text[:200]),
            retry_after=float(retry_after) if retry_after else None,
        )


class TmsClient:
    def __init__(self, base_url: str | None = None, limiter: SlidingWindowLimiter | None = None,
                 transport: httpx.BaseTransport | None = None, timeout_seconds: float = 8.0):
        # transport is only passed by tests, to swap the real network for a pretend TMS.
        self._http = httpx.Client(base_url=base_url or settings.tms_base_url,
                                  timeout=timeout_seconds, transport=transport)
        self._limiter = limiter or shared_limiter

    def _get(self, api_key: str, path: str, params: dict | None = None) -> dict:
        key_ref = fingerprint(api_key)
        self._limiter.acquire(key_ref)
        response = self._http.get(path, params=params, headers={"Authorization": f"Bearer {api_key}"})
        # Log the key's short fingerprint only, never the key or the headers.
        log.info("TMS GET %s -> %s (key %s)", path, response.status_code, key_ref[:8])

        if response.status_code == 429:
            error = TmsError.from_response(response)
            self._limiter.pause(key_ref, error.retry_after or 60)
            raise error
        if response.status_code >= 400:
            raise TmsError.from_response(response)
        return response.json()

    def get_ndr_page(self, api_key: str, page: int = 1, status: str = "open", per_page: int = 50) -> dict:
        """One page of the NDR list: {"data": [...], "page", "per_page", "total", "next_page"}.
        The list is oldest first; new NDRs appear at the end (docs/tms-notes.md)."""
        return self._get(api_key, "/v1/ndr", {"status": status, "page": page, "per_page": per_page})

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
