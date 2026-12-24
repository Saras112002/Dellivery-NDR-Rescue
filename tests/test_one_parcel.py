"""scripts/one_parcel.py against a small pretend TMS (no real network)."""
import json

import httpx
import pytest

from app.rate_limit import SlidingWindowLimiter
from app.tms_client import TmsClient
from scripts.one_parcel import build_parser, run

KEY = "tms_test_key"


class TinyTms:
    def __init__(self, serviceable=True):
        self.requests = []
        self.serviceable = serviceable
        self.shipment = {"awb": "DLVSTEST", "status": "NDR", "payment_mode": "COD", "opted_out": False,
                         "next_attempt": None, "address": {"line1": "108, Civil Lines", "pincode": "400013"},
                         "timeline": [{"at": "t0", "event": "DELIVERY_FAILED", "detail": "CUSTOMER_NOT_REACHABLE"}]}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/v1/sandbox/ndr":
            body = json.loads(request.content)
            return httpx.Response(201, json={"awb": "DLVSTEST", "reason_code": body["reason_code"]})
        if path.startswith("/v1/pincodes/"):
            return httpx.Response(200, json={"valid": True, "serviceable": self.serviceable})
        if request.method == "GET":
            return httpx.Response(200, json=self.shipment)
        if path.endswith("/reattempt"):
            body = json.loads(request.content)
            self.shipment["status"] = "REATTEMPT_SCHEDULED"
            self.shipment["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
            self.shipment["timeline"].append({"at": "t1", "event": "REATTEMPT_SCHEDULED", "detail": body["date"]})
        return httpx.Response(200, json=self.shipment)

    def paths(self):
        return [f"{r.method} {r.url.path}" for r in self.requests]


def make_client(tms, clock):
    limiter = SlidingWindowLimiter(clock=clock.time, sleep=clock.sleep)
    return TmsClient(base_url="https://tms.test", limiter=limiter, transport=httpx.MockTransport(tms.handler),
                     clock=clock.time, sleep=clock.sleep, jitter=lambda a, b: 0)


def test_reattempt_creates_one_parcel_writes_once_and_shows_the_timeline(clock):
    tms, lines = TinyTms(), []
    code = run(make_client(tms, clock), KEY, build_parser().parse_args(["reattempt", "--slot", "evening"]), lines.append)
    assert code == 0
    assert tms.paths() == ["POST /v1/sandbox/ndr", "POST /v1/shipments/DLVSTEST/reattempt",
                           "GET /v1/shipments/DLVSTEST"]
    assert "Idempotency-Key" in tms.requests[1].headers
    assert any("REATTEMPT_SCHEDULED" in line for line in lines)


def test_our_date_rule_refuses_before_anything_is_sent(clock):
    tms, lines = TinyTms(), []
    code = run(make_client(tms, clock), KEY, build_parser().parse_args(["reattempt", "--date", "2026-12-20"]),
               lines.append)
    assert code == 2
    assert tms.requests == []  # not even a test parcel was created


def test_unserviceable_pincode_is_refused_without_writing(clock):
    tms, lines = TinyTms(serviceable=False), []
    code = run(make_client(tms, clock), KEY, build_parser().parse_args(["address", "--pincode", "560001"]),
               lines.append)
    assert code == 1
    assert not any(p.endswith("/address") for p in tms.paths())
    assert any("not_serviceable" in line for line in lines)


def test_there_is_no_option_to_pass_another_key():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["prepaid", "--key", "tms_someone_else"])
