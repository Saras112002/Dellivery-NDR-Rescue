"""A pretend courier system (TMS) in memory, for tests and for scripts/replay_samples.py.

It has the same methods the conversation brain and the eval endpoints call on TmsClient, but no
network, no rate limit and no retries: those are tested on their own in tests/test_tms_*.py.
Every write is recorded, with the key it was made with, so a test can check exactly what was
written and on whose behalf.

Pincodes: 999999 is "invalid", 560001 is valid but not served; anything else is fine.
"""
from app.tms_client import TmsError, WriteResult


class PretendTms:
    PINCODES = {"999999": (False, False), "560001": (True, False)}

    def __init__(self, ndrs: dict[str, dict] | None = None, fail_with: Exception | None = None):
        self.ndrs = ndrs or {}  # awb -> NDR record, as GET /v1/ndr?awb= returns it
        self.fail_with = fail_with  # make every write raise this
        self.writes: list[tuple] = []
        self.keys_used: list[str] = []
        self.pincode_checks: list[str] = []
        self.pages_read: list[int] = []

    def _write(self, api_key, *call):
        self.keys_used.append(api_key)
        if self.fail_with:
            raise self.fail_with
        self.writes.append(call)
        return WriteResult({"status": "ok"}, "reply", 1, "key")

    def reattempt(self, api_key, awb, conversation_id, date, slot, note=""):
        return self._write(api_key, "reattempt", awb, date, slot)

    def update_address(self, api_key, awb, conversation_id, line1, landmark, city, pincode,
                       check_pincode_first=True):
        return self._write(api_key, "address", awb, line1, landmark, city, pincode, check_pincode_first)

    def switch_to_prepaid(self, api_key, awb, conversation_id):
        return self._write(api_key, "prepaid", awb)

    def return_to_brand(self, api_key, awb, conversation_id, reason):
        return self._write(api_key, "rto", awb)

    def opt_out(self, api_key, awb, conversation_id):
        return self._write(api_key, "opt_out", awb)

    def check_pincode(self, api_key, pincode):
        self.keys_used.append(api_key)
        self.pincode_checks.append(pincode)
        valid, serviceable = self.PINCODES.get(pincode, (True, True))
        return {"pincode": pincode, "valid": valid, "serviceable": serviceable}

    def create_sandbox_ndr(self, api_key, reason_code, language="en", customer_name="Test Probe"):
        """Like POST /v1/sandbox/ndr: a new test NDR with a fresh tracking number, kept for later reads."""
        self.keys_used.append(api_key)
        awb = f"DLVDEMO{len(self.ndrs) + 1}"
        self.ndrs[awb] = make_ndr(awb, reason_code, brand="Wakefit", name=customer_name, language=language)
        return self.ndrs[awb]

    def find_ndr(self, api_key, awb):
        self.keys_used.append(api_key)
        if api_key == "tms_bad_key":
            raise TmsError(401, "UNAUTHORIZED", "invalid API key")
        return self.ndrs.get(awb)

    def get_ndr_page(self, api_key, page=1, status="open", per_page=50):
        """The NDR list in insertion order (oldest first, like the real TMS), one page at a time."""
        self.keys_used.append(api_key)
        self.pages_read.append(page)
        records = list(self.ndrs.values())
        start = (page - 1) * per_page
        has_more = start + per_page < len(records)
        return {"data": records[start:start + per_page], "page": page, "per_page": per_page,
                "total": len(records), "next_page": page + 1 if has_more else None}

    def iter_ndrs(self, api_key, status="open", per_page=50):
        page = 1
        while page:
            body = self.get_ndr_page(api_key, page=page, status=status, per_page=per_page)
            yield from body["data"]
            page = body["next_page"]

    def writes_for(self, awb: str) -> list[tuple]:
        return [w for w in self.writes if w[1] == awb]


def make_ndr(awb: str, reason_code: str, brand: str = "BrandX", city: str = "Pune",
             name: str = "Priya Sharma", language: str | None = None, phone: str = "9000012345") -> dict:
    """An NDR record shaped like the TMS's (docs/tms-notes.md), with made-up customer details."""
    return {"ndr_id": f"NDR-{awb}", "awb": awb, "brand": brand, "reason_code": reason_code,
            "courier_remark": "test", "attempt_no": 1, "attempted_at": "2026-12-23T10:00:00.000Z",
            "payment_mode": "COD", "cod_amount": 499,
            "customer": {"name": name, "phone": phone, "preferred_language": language},
            "address": {"line1": "108, Civil Lines", "city": city, "pincode": "400013"},
            "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}], "status": "open"}
