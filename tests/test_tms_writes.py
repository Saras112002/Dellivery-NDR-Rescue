"""The five writes, against a pretend TMS that keeps state, remembers idempotency keys (like the real
one, see docs/tms-notes.md), and can fail or lose replies on command."""
import json
import logging

import httpx
import pytest

from app.rate_limit import SlidingWindowLimiter
from app.tms_client import (PincodeRejected, TmsClient, TmsError, WriteUnconfirmed, idempotency_key)

KEY = "tms_test_key"
AWB = "AWB1"
CONVO = "convo-1"


class PretendTms:
    """Write behaviour per POST, taken from `write_script` in order (default "ok"):
      "ok"            apply the write, reply 200
      "lose_500"      apply the write, but reply 500 (the reply is lost)
      "lose_timeout"  apply the write, but time out (the reply is lost)
      "fail_500"      do NOT apply, reply 500
      "fail_timeout"  do NOT apply, time out
      "409"           reply 409 conflict (the write applied earlier)
      "429"           reply 429 with Retry-After
      "reject:CODE"   reply 422 with that error code, do not apply
    Shipment reads follow `read_script` the same way ("ok" or "fail_500").
    """

    def __init__(self, write_script=(), read_script=(), pincodes=None):
        self.write_script = list(write_script)
        self.read_script = list(read_script)
        self.pincodes = pincodes or {"400013": (True, True), "560001": (True, False), "41102": (False, False)}
        self.shipment = {"awb": AWB, "status": "NDR", "payment_mode": "COD", "opted_out": False,
                         "next_attempt": None, "address": {"line1": "108, Civil Lines", "city": "Mumbai",
                                                           "pincode": "400013"}}
        self.seen_keys = {}  # idempotency key -> reply body, like the real TMS
        self.applied = 0  # how many times a write really changed the shipment
        self.requests = []
        self.retry_after = 7

    def posts(self):
        return [r for r in self.requests if r.method == "POST"]

    def shipment_reads(self):
        return [r for r in self.requests if r.method == "GET" and "/shipments/" in r.url.path]

    def _apply(self, action, body):
        s = self.shipment
        if action == "reattempt":
            s["status"], s["next_attempt"] = "REATTEMPT_SCHEDULED", {"date": body["date"], "slot": body["slot"]}
        elif action == "address":
            s["address"] = dict(body)
        elif action == "payment-mode":
            s["payment_mode"] = "PREPAID_PENDING"
        elif action == "rto":
            s["status"] = "RTO_CONFIRMED"
        elif action == "opt-out":
            s["opted_out"] = True
        self.applied += 1

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.method == "GET" and path.startswith("/v1/pincodes/"):
            valid, serviceable = self.pincodes[path.rsplit("/", 1)[1]]
            return httpx.Response(200, json={"valid": valid, "serviceable": serviceable})
        if request.method == "GET":
            mode = self.read_script.pop(0) if self.read_script else "ok"
            if mode == "fail_500":
                return httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "Upstream timeout"}})
            return httpx.Response(200, json=dict(self.shipment))

        action = path.rsplit("/", 1)[1]
        key = request.headers.get("Idempotency-Key")
        mode = self.write_script.pop(0) if self.write_script else "ok"
        if mode.startswith("reject:"):
            return httpx.Response(422, json={"error": {"code": mode.split(":")[1], "message": "no"}})
        if mode == "429":
            return httpx.Response(429, headers={"Retry-After": str(self.retry_after)},
                                  json={"error": {"code": "RATE_LIMITED", "message": "slow down"}})
        if mode == "409":
            return httpx.Response(409, json={"error": {"code": "CONFLICT", "message": "key in use"}})
        if mode in ("fail_500", "fail_timeout"):
            if mode == "fail_timeout":
                raise httpx.ReadTimeout("pretend timeout", request=request)
            return httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "Upstream timeout"}})

        # The write reaches the TMS: apply it once per idempotency key, like the real TMS.
        if key not in self.seen_keys:
            self._apply(action, json.loads(request.content or b"{}"))
            self.seen_keys[key] = dict(self.shipment)
        if mode == "lose_timeout":
            raise httpx.ReadTimeout("pretend timeout after saving", request=request)
        if mode == "lose_500":
            return httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "Upstream timeout"}})
        return httpx.Response(200, json=self.seen_keys[key])


def make_client(tms, clock):
    limiter = SlidingWindowLimiter(clock=clock.time, sleep=clock.sleep)
    return TmsClient(base_url="https://tms.test", limiter=limiter, transport=httpx.MockTransport(tms.handler),
                     clock=clock.time, sleep=clock.sleep, jitter=lambda a, b: 0)


def book(client):
    return client.reattempt(KEY, AWB, CONVO, date="2026-12-26", slot="morning")


# --- The normal case ------------------------------------------------------------------------

def test_success_is_one_write_and_no_extra_read(clock):
    tms = PretendTms()
    result = book(make_client(tms, clock))
    assert result.confirmed_by == "reply"
    assert len(tms.posts()) == 1
    assert tms.shipment_reads() == []  # C11: no "just in case" read
    assert tms.posts()[0].headers["Idempotency-Key"] == result.idempotency_key


# --- The lost-reply trap ----------------------------------------------------------------------

@pytest.mark.parametrize("lost", ["lose_500", "lose_timeout"])
def test_lost_reply_is_confirmed_by_reading_the_shipment_and_never_resent(clock, lost):
    tms = PretendTms(write_script=[lost])
    result = book(make_client(tms, clock))
    assert result.confirmed_by == "shipment_check"
    assert len(tms.posts()) == 1  # never sent twice
    assert tms.applied == 1  # booked exactly once
    assert result.shipment["next_attempt"] == {"date": "2026-12-26", "slot": "morning"}


@pytest.mark.parametrize("failure", ["fail_500", "fail_timeout"])
def test_write_that_did_not_apply_is_resent_with_the_same_key(clock, failure):
    tms = PretendTms(write_script=[failure, "ok"])
    result = book(make_client(tms, clock))
    assert result.confirmed_by == "reply"
    keys = [r.headers["Idempotency-Key"] for r in tms.posts()]
    assert len(keys) == 2 and keys[0] == keys[1]  # same key on the retry
    assert len(tms.shipment_reads()) == 1  # looked once before resending
    assert tms.applied == 1


def test_409_means_check_the_shipment_not_failure(clock):
    tms = PretendTms(write_script=["ok"])
    client = make_client(tms, clock)
    book(client)  # first booking applies
    tms.write_script = ["409"]
    result = book(client)  # a repeat that gets a conflict
    assert result.confirmed_by == "shipment_check"
    assert tms.applied == 1


def test_still_unclear_after_three_tries_is_unconfirmed(clock):
    tms = PretendTms(write_script=["fail_500", "fail_500", "fail_500"])
    with pytest.raises(WriteUnconfirmed) as caught:
        book(make_client(tms, clock))
    keys = {r.headers["Idempotency-Key"] for r in tms.posts()}
    assert len(tms.posts()) == 3 and len(keys) == 1
    assert caught.value.idempotency_key in keys  # so a later retry can reuse it (B4)
    assert tms.applied == 0


def test_failed_shipment_check_still_allows_a_retry(clock):
    tms = PretendTms(write_script=["fail_500", "ok"], read_script=["fail_500", "fail_500", "fail_500"])
    assert book(make_client(tms, clock)).confirmed_by == "reply"
    assert tms.applied == 1


def test_too_many_requests_beyond_the_budget_is_unconfirmed_quickly(clock):
    tms = PretendTms(write_script=["429"])
    tms.retry_after = 40
    with pytest.raises(WriteUnconfirmed):
        book(make_client(tms, clock))
    assert clock.sleeps == []


# --- Definite refusals --------------------------------------------------------------------------

@pytest.mark.parametrize("code", ["SUNDAY", "BAD_DATE", "BAD_SLOT"])
def test_definite_refusal_is_not_retried_or_checked(clock, code):
    tms = PretendTms(write_script=[f"reject:{code}"])
    with pytest.raises(TmsError) as caught:
        book(make_client(tms, clock))
    assert caught.value.code == code
    assert len(tms.posts()) == 1 and tms.shipment_reads() == []


# --- Each of the five writes is recognised when its reply is lost ----------------------------

@pytest.mark.parametrize("write", [
    lambda c: c.reattempt(KEY, AWB, CONVO, "2026-12-26", "evening"),
    lambda c: c.update_address(KEY, AWB, CONVO, "Flat 12", "Near City Mall", "Mumbai", "400013",
                               check_pincode_first=False),
    lambda c: c.switch_to_prepaid(KEY, AWB, CONVO),
    lambda c: c.return_to_brand(KEY, AWB, CONVO, "customer says never ordered"),
    lambda c: c.opt_out(KEY, AWB, CONVO),
], ids=["reattempt", "address", "prepaid", "rto", "opt_out"])
def test_every_write_is_recognised_after_a_lost_reply(clock, write):
    tms = PretendTms(write_script=["lose_500"])
    result = write(make_client(tms, clock))
    assert result.confirmed_by == "shipment_check"
    assert tms.applied == 1 and len(tms.posts()) == 1


def test_write_paths(clock):
    tms = PretendTms()
    c = make_client(tms, clock)
    c.reattempt(KEY, AWB, CONVO, "2026-12-26", "evening")
    c.update_address(KEY, AWB, CONVO, "Flat 12", "Near City Mall", "Mumbai", "400013", check_pincode_first=False)
    c.switch_to_prepaid(KEY, AWB, CONVO)
    c.return_to_brand(KEY, AWB, CONVO, "never ordered")
    c.opt_out(KEY, AWB, CONVO)
    assert [r.url.path.rsplit("/", 1)[1] for r in tms.posts()] == [
        "reattempt", "address", "payment-mode", "rto", "opt-out"]


# --- Duplicate-protection keys (C5) -----------------------------------------------------------

def test_idempotency_keys():
    base = idempotency_key(AWB, "reattempt", CONVO, {"date": "2026-12-26", "slot": "morning"})
    assert base == idempotency_key(AWB, "reattempt", CONVO, {"slot": "morning", "date": "2026-12-26"})
    assert base != idempotency_key(AWB, "reattempt", CONVO, {"date": "2026-12-25", "slot": "morning"})
    assert base != idempotency_key(AWB, "reattempt", "convo-2", {"date": "2026-12-26", "slot": "morning"})
    assert base != idempotency_key("AWB2", "reattempt", CONVO, {"date": "2026-12-26", "slot": "morning"})


def test_changed_choice_is_written_with_a_new_key(clock):
    tms = PretendTms()
    c = make_client(tms, clock)
    first = c.reattempt(KEY, AWB, CONVO, "2026-12-25", "morning")
    second = c.reattempt(KEY, AWB, CONVO, "2026-12-26", "evening")
    assert first.idempotency_key != second.idempotency_key
    assert tms.shipment["next_attempt"] == {"date": "2026-12-26", "slot": "evening"}


def test_return_reason_wording_does_not_change_the_key(clock):
    tms = PretendTms()
    c = make_client(tms, clock)
    a = c.return_to_brand(KEY, AWB, CONVO, "never ordered")
    b = c.return_to_brand(KEY, AWB, CONVO, "I did not order this")
    assert a.idempotency_key == b.idempotency_key
    assert tms.applied == 1


# --- Pincode rules (C6, C11) --------------------------------------------------------------------

@pytest.mark.parametrize("pincode, reason", [("41102", "invalid"), ("560001", "not_serviceable")])
def test_address_checks_the_pincode_first_and_never_writes_a_bad_one(clock, pincode, reason):
    tms = PretendTms()
    with pytest.raises(PincodeRejected) as caught:
        make_client(tms, clock).update_address(KEY, AWB, CONVO, "Flat 12", "Near Mall", "Mumbai", pincode)
    assert caught.value.reason == reason
    assert tms.posts() == []


def test_address_can_skip_a_pincode_check_already_done(clock):
    tms = PretendTms()
    make_client(tms, clock).update_address(KEY, AWB, CONVO, "Flat 12", "Near Mall", "Mumbai", "400013",
                                           check_pincode_first=False)
    assert [r.url.path for r in tms.requests] == [f"/v1/shipments/{AWB}/address"]  # one call only


@pytest.mark.parametrize("code, reason", [("BAD_PINCODE", "invalid"), ("NOT_SERVICEABLE", "not_serviceable")])
def test_tms_pincode_refusal_becomes_pincode_rejected(clock, code, reason):
    tms = PretendTms(write_script=[f"reject:{code}"])
    with pytest.raises(PincodeRejected) as caught:
        make_client(tms, clock).update_address(KEY, AWB, CONVO, "Flat 12", "Near Mall", "Mumbai", "400013",
                                               check_pincode_first=False)
    assert caught.value.reason == reason


# --- Privacy ------------------------------------------------------------------------------------

def test_logs_hold_neither_the_key_nor_the_address(clock, caplog):
    caplog.set_level(logging.INFO, logger="app.tms_client")
    tms = PretendTms(write_script=["lose_500"])
    make_client(tms, clock).update_address(KEY, AWB, CONVO, "Flat 12 Sunrise", "Near City Mall", "Mumbai",
                                           "400013", check_pincode_first=False)
    logs = caplog.text
    assert KEY not in logs
    assert "Sunrise" not in logs and "City Mall" not in logs
