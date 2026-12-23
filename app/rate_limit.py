"""Sliding-window rate limiter: at most 30 requests in any 60 seconds, per TMS access key.

Why a sliding window (decision C1 in docs/decisions.md): it remembers the time of each of the
key's last requests, so it can never send more than the limit in ANY rolling 60 seconds.
A token bucket could let 30 go at once and the 31st two seconds later.

Keys are identified by a fingerprint (see app/crypto.py), never by the key itself.
"""
import threading
import time
from collections import deque


class RateLimitWaitTooLong(Exception):
    """The wait needed for a free slot is longer than the caller can afford."""

    def __init__(self, wait_seconds: float):
        super().__init__(f"rate limit: would need to wait {wait_seconds:.1f} seconds")
        self.wait_seconds = wait_seconds


class SlidingWindowLimiter:
    def __init__(self, max_requests: int = 30, window_seconds: float = 60.0,
                 clock=time.monotonic, sleep=time.sleep):
        # clock and sleep are passed in so tests can use a pretend clock and never really wait.
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock
        self._sleep = sleep
        # The poller and judges' requests run at the same time; the lock stops two of them
        # taking the last free slot together.
        self._lock = threading.Lock()
        self._sent: dict[str, deque[float]] = {}  # key fingerprint -> times of recent requests
        self._paused_until: dict[str, float] = {}  # key fingerprint -> time a "429" pause ends

    def acquire(self, key_ref: str, max_wait: float | None = None) -> float:
        """Wait until this key may send a request, then record it. Returns the seconds waited.

        max_wait: if the wait needed is longer, raise RateLimitWaitTooLong instead of waiting
        (used for the 25-second budget per call, decision B10).
        """
        waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                sent = self._sent.setdefault(key_ref, deque())
                # Forget requests older than the window.
                while sent and sent[0] <= now - self.window_seconds:
                    sent.popleft()

                wait = self._paused_until.get(key_ref, 0.0) - now
                if wait <= 0 and len(sent) < self.max_requests:
                    sent.append(now)
                    return waited
                if wait <= 0:
                    # Full: wait until the oldest request leaves the window.
                    wait = sent[0] + self.window_seconds - now

            if max_wait is not None and waited + wait > max_wait:
                raise RateLimitWaitTooLong(waited + wait)
            # Sleep outside the lock, so other keys and callers are not blocked meanwhile.
            self._sleep(wait)
            waited += wait

    def pause(self, key_ref: str, seconds: float) -> None:
        """The server said "too many requests, retry after N seconds": pause this key for everyone."""
        with self._lock:
            until = self._clock() + seconds
            self._paused_until[key_ref] = max(until, self._paused_until.get(key_ref, 0.0))


# One limiter shared by the whole app, so every caller using the same key shares its 30 a minute.
shared_limiter = SlidingWindowLimiter()
