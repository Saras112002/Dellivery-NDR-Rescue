# TMS sandbox notes (learned by calling it, 22 Dec 2026)

Base URL: `https://d2fx6o52qv8n2b.cloudfront.net`. The pack's README listed `d1koyi9gmfyw6w.cloudfront.net`, which didn't load; that conflict is noted in discovery.md.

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
- At 50 per page, a full read is 40 pages. At 30 requests a minute, that takes more than a minute, so the poller must pace itself.
- An NDR record has the same fields as `ndr_events.jsonl`: `ndr_id, awb, brand, reason_code, courier_remark, attempt_no, attempted_at, payment_mode, cod_amount, customer{name, phone, preferred_language}, address{line1, city, pincode}, items[]`.
- There is no status field on the record itself; use the `status` query filter.
- `attempted_at` is shifted to recent dates in each tenant.

## Get one shipment
`GET /v1/shipments/{awb}` returns:
```json
{
  "awb": "...", "brand": "...", "status": "NDR",
  "payment_mode": "COD", "cod_amount": 399,
  "address": { "line1": "...", "city": "...", "pincode": "..." },
  "next_attempt": null,
  "opted_out": false,
  "timeline": [ { "at": "...", "event": "DELIVERY_FAILED", "detail": "CUSTOMER_NOT_REACHABLE" } ]
}
```
**Use this to check a write before retrying.** After an unclear write, look at `next_attempt` (reattempt), `address` (address update), `payment_mode` (prepaid), `status` (RTO), `opted_out` (opt-out) and the new `timeline` entries.

## Pincode check
`GET /v1/pincodes/{pincode}` returns `{ "pincode": "...", "valid": bool, "serviceable": bool }`.
- `400013` gives `valid: true, serviceable: true`.
- `41102` gives `valid: false, serviceable: false`.
- These are two separate checks. A pincode can be **valid but not serviceable**, and the reply to the customer should differ: "that pincode looks wrong" versus "we don't deliver there; the desk will contact you". (We haven't seen a valid-but-unserviceable case yet.)

## Still unknown
- Error body format for 4xx and 5xx responses
- The response to each write endpoint (reattempt, address, payment-mode, rto, opt-out)
- What happens when a write repeats the same `Idempotency-Key`
- The default `per_page` value
