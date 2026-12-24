# TMS sandbox notes (learned by calling it, 22 and 23 Dec 2026)

Base URL: `https://d2fx6o52qv8n2b.cloudfront.net`. The pack's README listed `d1koyi9gmfyw6w.cloudfront.net`, which didn't load; that conflict is noted in discovery.md.

The 23 Dec findings come from practice calls against **our own** tenant only (decision C8 in `docs/decisions.md`).
They created 5 test NDRs named "Test Probe" in our tenant (AWBs `DLVSDF15E307`, `DLVSEB912A8E`,
`DLVS784BD4F6`, `DLVS073D6E1A`, `DLVS43AF6E36`), plus `DLVSF5CE3D59`, `DLVS0239682B`, `DLVS2341F416` and `DLVSF7C20598` on 24 Dec, so our tenant had 2,009 NDRs. From then on, `scripts/one_parcel.py` creates one more test parcel each time it runs (first runs: `DLVSA8A37619`, `DLVS9B8C0A47`). The poller's live check on 24 Dec created `DLVS0D163CB9` ("Poller Check").

## Create a key
`POST /v1/sandbox/tenants` with `{"name": "..."}` returns:
```json
{ "tenant_id": "t...", "api_key": "tms_...", "ndr_events": 2000 }
```
Each tenant gets its own copy of the 2,000 NDR events. Use the key as `Authorization: Bearer <api_key>`.

## List NDRs
`GET /v1/ndr?status=open&page=1&per_page=2` returns:
```json
{ "data": [ <ndr>, ... ], "page": 1, "per_page": 2, "total": 2000, "next_page": 2 }
```
- `next_page` is null on the last page.
- **Default `per_page` is 50.**
- At 50 per page, a full read is 40+ pages. At 30 requests a minute, that takes more than a minute, so the poller must pace itself.
- An NDR record has the same fields as `ndr_events.jsonl`: `ndr_id, awb, brand, reason_code, courier_remark, attempt_no, attempted_at, payment_mode, cod_amount, customer{name, phone, preferred_language}, address{line1, city, pincode}, items[]`.
- The record has no status field in a normal list, but **filtering by `awb=` adds `"status"`** to the record.
- **`awb=` without `status` finds the NDR whether it is open or closed** (checked 24 Dec on `DLVSA8A37619`, a closed one: one result, `"status": "closed"`). So the eval start endpoint finds any NDR with one call.
- `attempted_at` is shifted to recent dates in each tenant.
- **Order: oldest first, NOT newest first.** The original 2,000 come first (by `ndr_id`); newly created NDRs appear **at the end of the last page**.
- **What moves an NDR to `status=closed`:** a scheduled re-attempt and RTO. Address update, prepaid (pending) and **opt-out stay `open`**. Because closed NDRs drop out of the open list, page positions shift, so "the last page I saw" is not stable.
- **Poller checked live (24 Dec):** the first run read 41 pages (2,006 open NDRs) in 65 seconds at our rate limit; after one new test NDR, the next run found it with exactly 2 calls (page 1 for the count, then page 41).
- **Consequence for the poller:** new NDRs are found by reading from the **last** page backwards until a page holds only NDRs we have already seen. Opt-outs stay in the open list, so the poller must check our own opt-out table.

## Get one shipment
`GET /v1/shipments/{awb}` returns:
```json
{
  "awb": "...", "brand": "...", "status": "NDR",
  "payment_mode": "COD", "cod_amount": 399,
  "address": { "line1": "...", "landmark": "...", "city": "...", "pincode": "..." },
  "next_attempt": null,
  "opted_out": false,
  "payment_link": "...",
  "timeline": [ { "at": "...", "event": "DELIVERY_FAILED", "detail": "CUSTOMER_NOT_REACHABLE" } ]
}
```
`landmark` appears only after an address update; `payment_link` only after a switch to prepaid.

## Writes: what each one returns and how to tell it applied
Every successful write returns **200** with a short shipment summary:
`{ awb, status, next_attempt, address, payment_mode, payment_link, opted_out }`.

| Write | Field that proves it applied | Status after | Timeline event (detail) |
|---|---|---|---|
| `reattempt` | `next_attempt == {"date", "slot"}` | `REATTEMPT_SCHEDULED` | `REATTEMPT_SCHEDULED` ("2026-12-24 evening: <note>") |
| `address` | `address` has our `line1`, `landmark`, `pincode` | `NDR` (unchanged) | `ADDRESS_UPDATED` ("<line1>, <pincode>") |
| `payment-mode` `{"mode":"prepaid"}` | `payment_mode == "PREPAID_PENDING"` (**not** "prepaid"), `payment_link` set | `NDR` (unchanged) | `PAYMENT_LINK_SENT` (the link) |
| `rto` | `status == "RTO_CONFIRMED"` | `RTO_CONFIRMED` | `RTO_CONFIRMED` (the reason) |
| `opt-out` | `opted_out == true` | `NDR` (unchanged) | `CUSTOMER_OPTED_OUT` ("") |

## Idempotency-Key behaviour
- **The same key with the same body:** 200, the original result again, **no** new timeline entry. Duplicates are prevented.
- **The same key with a different body:** 200 with the **original** result. The new body is silently ignored: no error, no 409, and no header saying it was a replay. This is why our key includes the write's content (decision C5); without it, a changed choice would be silently dropped.
- **No key at all:** the write is accepted (200). The TMS does not require the header, so we must always send it ourselves.
- We have not seen a 409. Decision C3 still treats one as "check the shipment".
- How long keys are remembered is still unknown.

## Validation and errors
Error body format, for every error seen: `{"error": {"code": "...", "message": "..."}}`.

| Status | Code | When |
|---|---|---|
| 401 | `UNAUTHORIZED` | missing or invalid API key |
| 404 | `NOT_FOUND` | unknown AWB |
| 422 | `BAD_DATE` | re-attempt date outside the window: "date must be between 2026-12-23 and 2026-12-26" (today to 3 days ahead) |
| 422 | `SUNDAY` | re-attempt on a Sunday, even inside the window: "No deliveries on Sunday" |
| 422 | `BAD_SLOT` | slot not morning, afternoon or evening |
| 422 | `BAD_PINCODE` | "pincode must be 6 digits" |
| 422 | `NOT_SERVICEABLE` | address write to a valid but unserviceable pincode |
| 500 | `INTERNAL` | "Upstream timeout": random, seen 2 times in about 50 calls, on reads too |

- Validation errors are **422**, not 400. They are real answers: never retry them.
- The date window matched "today to 3 days ahead" at 23:10 IST on 23 Dec (UTC was the same date then).
- **The TMS refuses a Sunday by itself (checked 24 Dec, 07:44 IST, test AWB `DLVSF5CE3D59`).** Sunday 27 Dec, inside the window, got 422 `SUNDAY` "No deliveries on Sunday". Monday 28 Dec got 422 `BAD_DATE` "date must be between 2026-12-24 and 2026-12-27". The window in that message still includes the Sunday: the range check and the Sunday check are separate. Nothing was booked.
- **We still check Sundays ourselves**, before reading the date back to the customer. The TMS refusal is only a backstop: if we relied on it, the customer would say "yes" to a date that then fails.
- **Not yet checked:** whether the TMS counts "today" in IST or UTC. Both were the same date at both checks. To find out, call between 00:00 and 05:30 IST, when UTC is still on the previous day.
- No rate-limit headers appear on normal replies.

## Danger: the TMS does not protect finished shipments
A re-attempt on a shipment that was already `RTO_CONFIRMED` was **accepted** and flipped it back to `REATTEMPT_SCHEDULED`. The TMS does not stop contradicting writes, so **our code must**: no write after a final outcome (RTO, opt-out) in that conversation, and one confirmed outcome per conversation.

## Pincode check
`GET /v1/pincodes/{pincode}` returns `{ "pincode": "...", "valid": bool, "serviceable": bool }`.
- `valid` looks like a **6-digit format check only**: `000000` and `999999` are "valid".
- **Valid but not serviceable is common:** `560001`, `600001`, `744101`, `194101`, `737101`, `999999`, `000000`.
- Serviceable: `400013`. Not valid: `41102` (5 digits).
- The address write itself also rejects these (`BAD_PINCODE`, `NOT_SERVICEABLE`). We still check first so we can ask the customer again **before** reading the address back for confirmation.

## Sandbox test NDRs
`POST /v1/sandbox/ndr` with `{"reason_code","language","customer_name"}` returns **201** with a full NDR record.
The other fields are copied from a template: brand Wakefit, the same phone, address `108, Civil Lines, Mumbai 400013`, and a courier remark that may not match the reason. `attempted_at` is the time of creation.

## Still unknown
- How long idempotency keys are remembered
- Whether the TMS counts "today" in IST or UTC (test between 00:00 and 05:30 IST)
- Whether a 409 ever happens
