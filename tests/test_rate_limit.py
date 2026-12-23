import pytest

from app.crypto import fingerprint
from app.rate_limit import RateLimitWaitTooLong, SlidingWindowLimiter


def make_limiter(clock, max_requests=30):
    return SlidingWindowLimiter(max_requests=max_requests, window_seconds=60,
                                clock=clock.time, sleep=clock.sleep)


def test_first_30_requests_go_straight_away(clock):
    limiter = make_limiter(clock)
    for _ in range(30):
        assert limiter.acquire("key-a") == 0
    assert clock.sleeps == []


def test_31st_request_waits_until_the_first_is_60_seconds_old(clock):
    limiter = make_limiter(clock)
    for _ in range(30):
        limiter.acquire("key-a")
    assert limiter.acquire("key-a") == 60
    assert clock.now == 60


def test_never_more_than_30_in_any_rolling_minute(clock):
    # One request per second for 30 seconds; the 31st (at second 30) must wait for second 60,
    # because the first one (at second 0) is still inside the window until then.
    limiter = make_limiter(clock)
    for _ in range(30):
        limiter.acquire("key-a")
        clock.advance(1)
    assert clock.now == 30
    assert limiter.acquire("key-a") == 30
    assert clock.now == 60


def test_keys_do_not_share_a_limit(clock):
    limiter = make_limiter(clock)
    for _ in range(30):
        limiter.acquire("key-a")
    assert limiter.acquire("key-b") == 0


def test_pause_after_too_many_requests(clock):
    limiter = make_limiter(clock)
    limiter.pause("key-a", 7)
    assert limiter.acquire("key-a") == 7
    assert limiter.acquire("key-b") == 0  # other keys are not paused


def test_refuses_a_wait_longer_than_the_budget(clock):
    limiter = make_limiter(clock, max_requests=1)
    limiter.acquire("key-a")
    with pytest.raises(RateLimitWaitTooLong):
        limiter.acquire("key-a", max_wait=25)
    assert clock.sleeps == []  # it did not wait at all
    assert limiter.acquire("key-a") == 60  # and the refused request took no slot


def test_fingerprint_is_stable_and_hides_the_key():
    assert fingerprint("tms_secret") == fingerprint("tms_secret")
    assert fingerprint("tms_secret") != fingerprint("tms_other")
    assert "tms_secret" not in fingerprint("tms_secret")
    assert len(fingerprint("tms_secret")) == 64
