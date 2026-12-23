# Progress log

One entry per build day: what was done, what we learned, what is next.
Decisions are in `docs/decisions.md`; TMS findings are in `docs/tms-notes.md`.

## Wednesday 23 December 2026 (end of day)

**Done**
- App skeleton: FastAPI with `/health`, settings read from `.env`, pinned packages.
- Database: six tables (shipments, conversations, messages, events, opt-outs, language-model usage).
- Safety: the judges' TMS key is stored encrypted per conversation; secrets never print or log.
- Re-attempt date rule in Indian time (today to 3 days ahead, never Sunday).
- Decisions log agreed and saved (`docs/decisions.md`).
- Practice calls to our own sandbox: reply shapes, status words, error format, idempotency behaviour.
- GitHub runs all tests on every push (first run passed).
- Sliding-window rate limiter: never more than 30 requests in any 60 seconds per key.
- TMS client with page-by-page reading, checked live: 41 pages, 2,003 records, no "too many requests".
- Tests: 29, all passing.

**Learned**
- The TMS silently returns the old result when an idempotency key is reused with different content, so our key includes the content (C5).
- The TMS accepts a re-attempt on a shipment already being returned, so our code must block contradicting writes (C12).
- The NDR list is oldest first; new NDRs appear at the end (C13).
- Two copies of the app would each think they had the full 30 requests a minute; run one copy (C14).
- Random "Upstream timeout" server errors happen on reads too (about 1 in 25 calls).

**Not done yet**
- Deploy: waiting on the hosting choice (Render with Neon, Railway, or Supabase).

**Next (Thursday 24 December)**
- Client retries and the 25-second budget; the five write methods with idempotency and check-before-retry.
- Practice call: does the TMS reject a Sunday inside the 3-day window?
- Poller, masking of personal details, language-model call, conversation rules.
