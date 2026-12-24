"""Page-by-page reading, against a pretend TMS (httpx.MockTransport: no real network)."""
import httpx
import pytest

from app.rate_limit import SlidingWindowLimiter
from app.tms_client import TmsClient, TmsError

KEY = "tms_test_key"


def pretend_tms(total_records, per_page, requests_seen):
    """A pretend TMS that serves `total_records` NDRs, `per_page` at a time, and records each request."""
    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        page = int(request.url.params["page"])
        start = (page - 1) * per_page
        data = [{"awb": f"AWB{i}"} for i in range(start, min(start + per_page, total_records))]
        has_more = start + per_page < total_records
        return httpx.Response(200, json={"data": data, "page": page, "per_page": per_page,
                                         "total": total_records, "next_page": page + 1 if has_more else None})
    return handler


def make_client(handler, clock, max_requests=30):
    # Page reading is the poller's job and nobody waits on it, so it gets a long time budget
    # (the 25-second budget is for judges' requests; see tests/test_tms_retries.py).
    limiter = SlidingWindowLimiter(max_requests=max_requests, window_seconds=60,
                                   clock=clock.time, sleep=clock.sleep)
    return TmsClient(base_url="https://tms.test", limiter=limiter, transport=httpx.MockTransport(handler),
                     budget_seconds=600, clock=clock.time, sleep=clock.sleep, jitter=lambda a, b: 0)


def test_reads_every_page_until_next_page_is_null(clock):
    seen = []
    client = make_client(pretend_tms(total_records=5, per_page=2, requests_seen=seen), clock)
    awbs = [ndr["awb"] for ndr in client.iter_ndrs(KEY, per_page=2)]
    assert awbs == ["AWB0", "AWB1", "AWB2", "AWB3", "AWB4"]
    assert [r.url.params["page"] for r in seen] == ["1", "2", "3"]
    assert seen[0].url.params["status"] == "open"
    assert seen[0].headers["Authorization"] == f"Bearer {KEY}"


def test_single_page(clock):
    seen = []
    client = make_client(pretend_tms(total_records=1, per_page=50, requests_seen=seen), clock)
    assert len(list(client.iter_ndrs(KEY))) == 1
    assert len(seen) == 1


def test_fetches_the_next_page_only_when_needed(clock):
    seen = []
    client = make_client(pretend_tms(total_records=100, per_page=10, requests_seen=seen), clock)
    first = next(client.iter_ndrs(KEY, per_page=10))
    assert first["awb"] == "AWB0"
    assert len(seen) == 1  # stopping early cost one request, not ten


def test_stops_at_the_page_limit_if_the_server_never_ends(clock):
    seen = []

    def endless(request):
        seen.append(request)
        page = int(request.url.params["page"])
        return httpx.Response(200, json={"data": [{"awb": f"P{page}"}], "next_page": page + 1})

    client = make_client(endless, clock)
    assert len(list(client.iter_ndrs(KEY, max_pages=5))) == 5
    assert len(seen) == 5


def test_every_page_goes_through_the_rate_limiter(clock):
    seen = []
    client = make_client(pretend_tms(total_records=3, per_page=1, requests_seen=seen), clock, max_requests=2)
    list(client.iter_ndrs(KEY, per_page=1))
    assert clock.sleeps == [60]  # the third page waited for a free slot


def test_error_reply_becomes_a_clear_error(clock):
    def unauthorised(request):
        return httpx.Response(401, json={"error": {"code": "UNAUTHORIZED", "message": "Missing or invalid API key"}})

    client = make_client(unauthorised, clock)
    with pytest.raises(TmsError) as caught:
        client.get_ndr_page(KEY)
    assert caught.value.status == 401
    assert caught.value.code == "UNAUTHORIZED"
    assert KEY not in str(caught.value)  # the key never appears in the error



def test_find_ndr_is_one_call_without_a_status_filter(clock):
    seen = []

    def handler(request):
        seen.append(request)
        awb = request.url.params["awb"]
        data = [{"awb": awb, "status": "closed"}] if awb == "DLVS1" else []
        return httpx.Response(200, json={"data": data, "page": 1, "per_page": 50, "total": len(data),
                                         "next_page": None})

    client = make_client(handler, clock)
    assert client.find_ndr(KEY, "DLVS1") == {"awb": "DLVS1", "status": "closed"}
    assert client.find_ndr(KEY, "MISSING") is None
    assert len(seen) == 2 and "status" not in seen[0].url.params  # open or closed, one call each


def test_pincode_never_appears_in_the_log(clock, caplog):
    def handler(request):
        return httpx.Response(200, json={"pincode": "411021", "valid": True, "serviceable": True})

    client = make_client(handler, clock)
    with caplog.at_level("INFO"):
        client.check_pincode(KEY, "411021")
    assert "411021" not in caplog.text and "/v1/pincodes/<pincode>" in caplog.text
    assert KEY not in caplog.text
