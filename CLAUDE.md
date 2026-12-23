# CLAUDE.md: Dellivery NDR Rescue (India AI Open, Round 2, FDE Build)

## Read this first: how to work with me
- I'm Saras. Half my score is a 20-minute walkthrough where I must explain every line. So:
  - Make small changes, one feature at a time. After each one, explain in plain words what changed and why.
  - Don't add libraries or patterns I didn't ask for. Prefer boring and readable over clever.
  - Ask before any big structural decision.
- Commit often with clear messages. The judges read the commit history, and the repo was created after 21 Dec.
- Never commit secrets. Keep `.env` in `.gitignore` and keep `.env.example` current.
- Keep `README.md`'s "AI usage log" up to date: what AI wrote, what I checked, what I changed.
- Every build task is on the Notion board "Dellivery NDR Rescue: build tasks". When a task is finished (committed and tests pass), mark it **Done** there straight away; mark it **In progress** when starting it. New tasks that come up go on the board too.
- I'm on Windows with Python 3.12.

## Deadline and scoring
- Submit by **Sun 27 Dec, 11:59 PM IST**. Target Saturday night. The live link must stay up until 31 Jan.
- Scoring: 50% project, tested on the live link, step-wise; 50% AI walkthrough of my code.
- Project points:
  - Discovery 10
  - TMS integration 15
  - Conversation agent 20
  - Write-back + timeline 15
  - Ops console 15
  - Safety 10
  - Engineering (deploy, docs, tests) 15
  - Bonus +30
- Mandatory items count only if they work live.
- Required in the repo: `docs/discovery.md` (max 2 pages), `README.md` (setup, `.env.example`, test logins, feature status, AI usage log), `ARCHITECTURE.md` (diagram, data model, trade-offs).
- The walkthrough will ask about:
  - a role-play explaining a wrong reschedule to the ops head
  - my scoping trade-offs
  - what I'd measure in week 1 of a real rollout

## The problem, in one paragraph
Dellivery is a courier for about 2,000 D2C brands. About 18% of cash-on-delivery parcels fail on the first attempt (an NDR). If nobody fixes it, the parcel goes back to the brand (RTO), costing ₹150-200. Today a 40-person desk phones customers from a spreadsheet and reaches about 35% of them. We build an agent that:
1. finds each new NDR in the TMS
2. chats with the customer in their language
3. reaches one structured outcome
4. writes it back to the TMS **exactly once**
5. shows everything to the desk, who can take over any chat

Client success targets: RTO from 31% to under 24%, re-attempt success over 70%, median time to resolve under 2 hours, first contact within 30 minutes, cost under ₹10 per rescued shipment.

## Architecture (keep it this simple)
```
TMS sandbox ──poll──> TMS client ──> Orchestrator (rules) ──> LLM (understand + phrase only)
     ^                 (retry, rate     |        ^
     |                  limit, pages,   v        |
     └──write once──── idempotency)   Chat channel (web chat) <── customer
                                        |
                       Database (shipments, conversations, messages, timeline, usage)
                                        |
                       Ops console (list, filters, conversation view, takeover, metrics)
                       Eval endpoints (/api/eval/...) used by the judges' tests
```
**Core rule:** the LLM never decides a TMS write. It returns structured JSON. Code validates it, gets the customer to confirm, then writes.

## Stack (decided)
- FastAPI, SQLAlchemy (or SQLModel), httpx, APScheduler for polling and reminders, Jinja2 templates with a little vanilla JS. No React.
- DB: Postgres in production (Neon or Supabase free tier), SQLite locally.
- LLM: OpenRouter with a Gemini Flash model. Log tokens and cost for every call.
- Hosting: Render free web service, kept awake by an external pinger every 5 minutes; fallback is Railway Hobby. The app must not sleep, or the judges' tests may time out.
- Tests: pytest, with a mocked TMS that randomly returns 500s and loses responses.

## TMS sandbox API
**Also read `docs/tms-notes.md`.** It has the real response shapes from our first calls: the tenant key reply, the NDR list (`data`, `page`, `per_page`, `total`, `next_page`), the shipment record (`status`, `next_attempt`, `opted_out`, `timeline`) and the pincode reply (`valid` and `serviceable`, which are separate checks).

Base URL: `https://d2fx6o52qv8n2b.cloudfront.net` (docs at `/`).

The pack's README gives a different host, `d1koyi9gmfyw6w.cloudfront.net`, which didn't load. Use the portal's host above and note the conflict in `discovery.md`.

- Auth: `Authorization: Bearer <key>`. Create a key with `POST /v1/sandbox/tenants`, body `{"name"}`.
- `GET /v1/ndr?status=open|closed&page=&per_page=50&awb=` returns a paginated list. Keep reading until `next_page` is null.
- `GET /v1/shipments/{awb}` returns status and timeline. **Use it to check a write before retrying.**
- Writes (always send an `Idempotency-Key` header):
  - `POST /v1/shipments/{awb}/reattempt` with `{"date":"YYYY-MM-DD","slot":"morning|afternoon|evening","note"}`
  - `POST /v1/shipments/{awb}/address` with `{"line1","landmark","city","pincode"}`
  - `POST /v1/shipments/{awb}/payment-mode` with `{"mode":"prepaid"}` (the TMS sends the payment link itself)
  - `POST /v1/shipments/{awb}/rto` with `{"reason"}`
  - `POST /v1/shipments/{awb}/opt-out` with `{}`
- `GET /v1/pincodes/{pincode}` checks serviceability. **Call it before any address write.**
- `POST /v1/webhooks` exists, but the TMS engineer said it drops events. **We poll.**
- `POST /v1/sandbox/ndr` with `{"reason_code","language","customer_name"}` creates a test NDR.
- Limits: 30 requests/min per key. A 429 comes with `Retry-After`. Random 5xx errors happen, so retry with backoff.
- Unknown until we call it: response shapes, error formats, defaults, how long idempotency keys are kept. Record what we learn in `docs/tms-notes.md`.

### TMS client rules (M2)
- Use one client class, and **pass the API key per call**: the eval endpoints receive the judges' own `tms_api_key`.
- Rate limiting: a sliding window of 30 requests per 60 seconds **per key** (changed from a token bucket on 23 Dec; see `docs/decisions.md` C1). Always honour `Retry-After`.
- Retries: on 5xx, 429 and timeouts, use exponential backoff with jitter, up to 3 tries, 8 s per try, 25 s budget per call. A 409 on a repeated idempotency key means "check the shipment", not failure (`docs/decisions.md` B10, C3).
- Idempotency: the key is deterministic and includes the write's content, e.g. `sha256(f"{awb}:{action}:{conversation_id}:{content}")` where content is date+slot or the address fields. The same logical write always uses the same key, including retries and restarts; a changed choice gets a new key (`docs/decisions.md` C5).
- Fewest calls per message: one write, plus one shipment read only when the write is unclear. Assume the judges share the 30/min limit on their key (`docs/decisions.md` C11).
- **Lost response trap:** the judges' TMS sometimes saves a write but loses the reply. On a timeout or 5xx for a write, retry with the **same** idempotency key. If it's still unclear, `GET /v1/shipments/{awb}` to see whether it already applied. Never double-book.

## Eval endpoints (names must match exactly; enabled by an env flag, e.g. `EVAL_HOOKS_ENABLED=true`)
- `POST /api/eval/conversations`, body `{"awb","tms_api_key"}`. Reads that shipment's NDR from the TMS with that key, starts the right conversation, and returns `{"conversation_id","messages":[{"text"}]}`.
- `POST /api/eval/conversations/{id}/messages`, body `{"text"}`. Delivers one customer message and returns `{"messages":[{"text"}]}` **only after it has finished acting**, including any TMS write-back. This call is synchronous.
- The judges play customers in English, Hinglish, Hindi and Tamil, then check the TMS state.

## Business rules (from the client brief and kick-off call)
- Re-attempt dates run from **today to 3 days ahead, in IST, never Sunday**. Slots: morning, afternoon or evening. If the customer asks for a Sunday or a date out of range, offer valid options.
- Address fixes need house number, landmark and pincode. The pincode is often wrong: check it with `/v1/pincodes`, and if it isn't serviceable, ask again.
- "I never ordered this": ask once. If they insist, write RTO. Don't argue.
- No cash: switch to prepaid via `/payment-mode`. **Never** offer a discount, refund or free delivery.
- No reply: send one reminder, then hand to the ops queue. No spam. The reminder delay comes from env (e.g. `REMINDER_AFTER_MIN`).
- "STOP", in any language or script: call `/opt-out`, confirm once, and never message again.
- Abuse: close politely, offer the ops contact, **no write-back**.
- Off-topic ("who won the match?"): steer back to the delivery.
- Always read the outcome back to the customer and get a "yes" before writing.
- Reply in the customer's language. The NDR's `preferred_language` is often missing or wrong (613 of 2,000 are null), so detect it from the customer's reply. Bonus: reply in Hindi or Tamil script when they write in it.

## The 9 outcomes (the agent's output labels; they match `sample_conversations.jsonl` gold)
| Outcome | Extra fields | TMS write? |
|---|---|---|
| `reattempt` | `day_offset`, `slot` | yes, reattempt |
| `address_update` | `line1`, `landmark`, `pincode` | yes, address (after pincode check) |
| `prepaid` | none | yes, payment-mode |
| `rto` | none | yes, rto |
| `opt_out` | none | yes, opt-out |
| `no_reply` | none | no; one reminder, then ops queue |
| `close_politely` | none | no |
| `redirect` | none | no; steer back |
| `no_promise` | none | no; offer re-attempt or return |

## Privacy (M6)
- Before every LLM call, mask the customer's name, phone numbers, and the digits in addresses (house numbers, pincodes) with tokens like `<NUM_1>` and `<PIN_1>`. Keep the token map in memory, ask the LLM to return the tokens unchanged, then restore real values in code.
- Logs never contain raw phone numbers or addresses.
- Trade-off to document: street and landmark words still reach the LLM, because masking them would break understanding.

## Data facts (from the pilot pack)
- `ndr_events.jsonl`: 2,000 events, all COD.
  - Reasons: CUSTOMER_NOT_REACHABLE 757, ADDRESS_ISSUE 462, FUTURE_DELIVERY_REQUESTED 270, CUSTOMER_REFUSED 266, COD_NOT_READY 245.
  - `attempt_no` is 1 or 2.
- `sample_conversations.jsonl`: 300 conversations (en 94, hinglish 88, hi 69, ta 49) with gold outcomes. Use it for the eval harness (G1). 11 of them include a wrong pincode first (`must_reject_pincode`).

## Data model (starting point)
- `shipments`: the NDR snapshot (awb, brand, reason, payment, masked customer refs)
- `conversations`: awb, status, language, outcome, assigned_to (bot or a human)
- `messages`: who sent it, text, time
- `events`: the per-shipment timeline. Every NDR seen, message, LLM call, validation, TMS write attempt and result, reminder, takeover and opt-out.
- `opt_outs`: one row per opted-out customer
- `llm_usage`: tokens and ₹ cost per call, per conversation
- `brand_configs` (G2): tone, allowed actions, languages

## Ops console (M5)
- Live list of conversations, with filters for status, reason, brand and language
- Conversation view with the full timeline
- "Take over" button: the bot stops, and a human replies from the console
- Metrics: contacted, resolved, rescued %, median time to resolve, ₹ per rescue
- A simple login. Put the test credentials in the README.

## Customer channel
- A WhatsApp-style web chat page per conversation, at `/chat/{conversation_id}`, with tap-to-pick slot and date chips.
- Telegram is an optional second channel, only if time allows.

## Build order (about 2 hours a night Wed to Fri, 5 hours Saturday, Sunday as buffer)
Already done (Tue): repo created, sandbox key in `.env`, first calls made, `docs/tms-notes.md` written.
1. **Wed:** FastAPI skeleton, config from `.env`, DB models, deploy a hello app live (Render plus a pinger, database on Neon). Then start the TMS client: rate limit, retries, pagination.
2. **Thu:** finish the TMS client (idempotency keys, check-before-retry using `GET /v1/shipments/{awb}`) with tests against a flaky mock. Poller. Conversation agent: state machine, LLM extraction, masking.
3. **Fri:** the two eval endpoints, STOP and abuse handling, write-back, timeline, web chat page, reminder job.
4. **Sat:** ops console (list, view, takeover, metrics), eval harness on the 300 samples plus cost, Hindi and Tamil script replies, README, ARCHITECTURE and discovery. Submit.
5. **Sun:** buffer and walkthrough practice. Per-brand config and voice only if everything else works live.

## Definition of done for any feature
It works on the live link, has a test or a manual check written down, is logged to the timeline, and I can explain it.
