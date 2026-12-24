"""Retries and the 25-second budget, against a pretend TMS that follows a script of replies."""
import httpx
import pytest

from app.rate_limit import SlidingWindowLimiter
from app.tms_client import TmsClient, TmsError, TmsUnavailable

KEY = "tms_test_key"
OK = {"awb": "AWB1", "status": "NDR"}


def scripted_tms(script, clock, seconds_per_reply=0.0):
    """Each item in `script` is the next reply: a status code, or "timeout".
    Records the requests it receives in handler.requests."""
    replies = list(script)

    def handler(request: httpx.Request) -> httpx.Response:
        handler.requests.append(request)
        clock.advance(seconds_per_reply)
        reply = replies.pop(0)
        if reply == "timeout":
            raise httpx.ReadTimeout("pretend timeout", request=request)
        if reply == 200:
            return httpx.Response(200, json=OK)
        if reply == 429:
            return httpx.Response(429, headers={"Retry-After": str(handler.retry_after)},
                                  json={"error": {"code": "RATE_LIMITED", "message": "slow down"}})
        return httpx.Response(reply, json={"error": {"code": f"E{reply}", "message": "pretend error"}})

    handler.requests = []
    handler.retry_after = 7
    return handler


def make_client(handler, clock):
    limiter = SlidingWindowLimiter(clock=clock.time, sleep=clock.sleep)
    return TmsClient(base_url="https://tms.test", limiter=limiter, transport=httpx.MockTransport(handler),
                     clock=clock.time, sleep=clock.sleep, jitter=lambda a, b: 0)


def test_server_errors_then_success(clock):
    tms = scripted_tms([500, 503, 200], clock)
    assert make_client(tms, clock).get_shipment(KEY, "AWB1") == OK
    assert len(tms.requests) == 3
    assert clock.sleeps == [1, 2]  # waits grow: about 1 second, then 2


def test_gives_up_after_three_tries(clock):
    tms = scripted_tms([500, 500, 500], clock)
    with pytest.raises(TmsUnavailable) as caught:
        make_client(tms, clock).get_shipment(KEY, "AWB1")
    assert caught.value.tries == 3
    assert len(tms.requests) == 3


def test_timeout_is_retried(clock):
    tms = scripted_tms(["timeout", 200], clock)
    assert make_client(tms, clock).get_shipment(KEY, "AWB1") == OK
    assert len(tms.requests) == 2


@pytest.mark.parametrize("status", [400, 401, 404, 409, 422])
def test_definite_answers_are_not_retried(clock, status):
    tms = scripted_tms([status], clock)
    with pytest.raises(TmsError) as caught:
        make_client(tms, clock).get_shipment(KEY, "AWB1")
    assert caught.value.status == status
    assert len(tms.requests) == 1


def test_too_many_requests_waits_as_told_then_retries(clock):
    tms = scripted_tms([429, 200], clock)
    assert make_client(tms, clock).get_shipment(KEY, "AWB1") == OK
    assert clock.sleeps == [7]  # exactly the server's Retry-After, nothing more


def test_too_many_requests_with_a_wait_beyond_the_budget_gives_up_at_once(clock):
    tms = scripted_tms([429, 200], clock)
    tms.retry_after = 40  # longer than the 25-second budget
    with pytest.raises(TmsUnavailable):
        make_client(tms, clock).get_shipment(KEY, "AWB1")
    assert clock.sleeps == []  # it did not sit waiting 40 seconds
    assert len(tms.requests) == 1


def test_no_retry_that_would_overrun_the_budget(clock):
    # The first try takes 24.5 seconds and fails; a retry would end after the 25-second budget.
    tms = scripted_tms([500, 200], clock, seconds_per_reply=24.5)
    with pytest.raises(TmsUnavailable):
        make_client(tms, clock).get_shipment(KEY, "AWB1")
    assert len(tms.requests) == 1


def test_each_try_gives_up_after_8_seconds(clock):
    tms = scripted_tms([200], clock)
    make_client(tms, clock).get_shipment(KEY, "AWB1")
    assert tms.requests[0].extensions["timeout"]["read"] == 8


def test_last_try_gets_only_the_time_left(clock):
    # Tries take 10 seconds each: the third try may only use what is left of the 25 seconds.
    tms = scripted_tms([500, 500, 200], clock, seconds_per_reply=10)
    make_client(tms, clock).get_shipment(KEY, "AWB1")
    assert tms.requests[2].extensions["timeout"]["read"] == pytest.approx(25 - 23)


def test_pincode_and_shipment_paths(clock):
    tms = scripted_tms([200, 200], clock)
    client = make_client(tms, clock)
    client.get_shipment(KEY, "AWB1")
    client.check_pincode(KEY, "400013")
    assert [r.url.path for r in tms.requests] == ["/v1/shipments/AWB1", "/v1/pincodes/400013"]
