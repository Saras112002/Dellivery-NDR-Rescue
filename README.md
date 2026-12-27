# Dellivery NDR Rescue

An agent that rescues failed cash-on-delivery parcels for Dellivery. It finds each new failed delivery
(NDR) in the courier system (TMS), chats with the customer in English, Hinglish, Hindi or Tamil,
reaches one structured outcome, reads it back, writes it to the TMS **exactly once**, and shows
everything to the ops desk, who can take over any chat.

- **Live app:** https://dellivery-ndr-rescue-eqx0.onrender.com (health check: [/health](https://dellivery-ndr-rescue-eqx0.onrender.com/health))
- **Design:** [ARCHITECTURE.md](ARCHITECTURE.md) · **Discovery:** [docs/discovery.md](docs/discovery.md) ·
  **Decisions:** [docs/decisions.md](docs/decisions.md) · **TMS findings:** [docs/tms-notes.md](docs/tms-notes.md)

## Test logins (ops console)

Console: https://dellivery-ndr-rescue-eqx0.onrender.com/console/login

| Name | Password |
|---|---|
| `asha` | `Devpass123!` |
| `ravi` | `Devpass456!` |

These are demo accounts for the judges only.

## Setup (Windows, Python 3.12)

```
git clone https://github.com/Saras112002/Dellivery-NDR-Rescue.git
cd Dellivery-NDR-Rescue
py -3.12 -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env        (then fill in the values, see below; the app will not start
                              without a valid KEY_ENCRYPTION_SECRET, and tells you how to make one)
venv\Scripts\python -m uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000/health`, then `http://127.0.0.1:8000/console/login`.
Locally the database is a SQLite file (`local.db`); on the live app it is Postgres (`DATABASE_URL`).

### Settings (`.env`, see [.env.example](.env.example))

| Variable | What it is |
|---|---|
| `TMS_BASE_URL` | The TMS sandbox (`https://d2fx6o52qv8n2b.cloudfront.net`) |
| `TMS_API_KEY` | Our own sandbox key, used by the poller and the console's "Start a chat" |
| `DATABASE_URL` | Postgres on the live app; leave unset locally to use SQLite |
| `KEY_ENCRYPTION_SECRET` | Fernet key: encrypts stored TMS keys, keys the phone fingerprints, signs console sessions. Never change it after go-live |
| `EVAL_HOOKS_ENABLED` | `true` turns on the judges' endpoints |
| `OPS_USERS` | Desk logins, `name:password,name:password` |
| `OPS_CONTACT` | How customers reach a person, quoted in close and hand-over messages |
| `REMINDER_AFTER_MIN`, `OPS_QUEUE_AFTER_MIN` | Reminder timers (30 and 30; 1 and 1 on the live demo) |
| `JOBS_ENABLED`, `POLLER_ENABLED`, `POLL_EVERY_MIN` | Background jobs inside the app |
| `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` | The language model; without a key a stub is used (buttons and word lists still work) |
| `LLM_INPUT_USD_PER_MILLION`, `LLM_OUTPUT_USD_PER_MILLION`, `USD_TO_INR` | For the rupee cost per call |

Never commit `.env`. Deploying: [docs/deploy-render.md](docs/deploy-render.md) lists every variable with its live value.

## Tests

```
venv\Scripts\python -m pytest -q
```

370 tests, run by GitHub Actions on every push. The TMS is faked: random server errors, lost replies,
"too many requests", and a stateful pretend TMS that records every write.

## Judges' endpoints

```
POST /api/eval/conversations                {"awb": "...", "tms_api_key": "..."}
     -> {"conversation_id": "...", "messages": [{"text": "..."}]}
POST /api/eval/conversations/{id}/messages  {"text": "..."}
     -> {"messages": [{"text": "..."}]}      (returns only after any TMS write is done)
```

## Feature status

"Built" means built and covered by tests locally. Live checks happen after deploy.

| Area | Status | Where |
|---|---|---|
| Discovery | Draft, under review | `docs/discovery.md`, `docs/tms-notes.md` |
| TMS integration: paging, 30/min rate limit per key, retries with backoff, `Retry-After` | Built; checked live on our sandbox | `app/tms_client.py`, `app/rate_limit.py` |
| Exactly-once writes: content-based idempotency key, check the shipment before retrying | Built; checked live (one timeline entry for a repeated booking) | `app/tms_client.py` |
| Poller: first run saves existing NDRs, then new ones start chats (2 calls per run) | Built; checked live | `app/poller.py` |
| Conversation agent: 9 outcomes, rules in code, read-back and clear yes, 4 languages | Built | `app/conversation.py`, `app/rules.py`, `app/replies.py` |
| Language model (Gemini Flash via OpenRouter), JSON output, retry, desk on failure, cost logged | Built; 300/300 samples with Gemini 3.1 Flash Lite (`docs/eval-results.md`) | `app/openrouter.py` |
| Masking of names, phones and address digits before the model | Built | `app/masking.py` |
| Write-back and timeline of every step | Built | `app/conversation.py`, `events` table |
| Judges' endpoints | Built | `app/eval_api.py` |
| Web chat with date and slot buttons | Built | `app/chat.py` |
| Reminder: one reminder, then the ops queue | Built | `app/jobs.py` |
| Ops console: login, list and filters, conversation view, takeover, metrics | Built | `app/console.py` |
| "Start a demo chat": pick a reason and a language, get a fresh sandbox test parcel and its customer chat | Built | `app/console.py` (`/console/api/demo`) |
| Plain-English labels and timeline lines in the console (raw codes in tooltips, raw detail folded) | Built | `app/labels.py` |
| Safety: STOP in 4 languages, abuse before STOP, no promises, no contradicting writes | Built | `app/rules.py`, `app/conversation.py` |
| Evaluation on the 300 samples | 300/300 with Gemini 3.1 Flash Lite (stub baseline 61/300) | `scripts/replay_samples.py`, `docs/eval-results.md` |
| Deploy | Live on Render with Neon Postgres; release checks Part 1 and Part 2 run on the live link | `docs/deploy-render.md`, `docs/release-check.md` |
| Per-brand rules: allowed actions and slots per brand (demo: Nykaa no prepaid, Pepperfry afternoon or evening only), shown on the conversation view | Built; every brand in the judges' data keeps the default rules (tested), so it is not visible on a live demo chat (sandbox parcels are Wakefit) | `app/brand_config.json`, `app/brands.py` |
| Not built | WhatsApp or Telegram, per-brand tone, voice | |

## Known limitations

- **A burst of courier calls can send a booking to the desk.** The courier's system allows 30 requests a
  minute per key, and the app keeps to that with its own limiter. If one key gets more than about 30
  calls a minute (for example, many tests at once on a shared key), a write waits for a free slot for at
  most 25 seconds. If none frees up, nothing is written, the customer is told the team will confirm,
  and the chat goes to the ops queue. Waiting longer would risk the caller's request timing out first,
  and guessing would risk a double booking. Seen once in our own testing on 26 Dec.
- **A restart in the middle of a write can mislabel the chat.** Nothing is saved until the bot replies,
  so if the app restarts between the customer's "yes" and the reply, that "yes" is lost and the chat goes
  back to waiting for a confirmation. A repeated "yes" reuses the same idempotency key, so the parcel is
  never booked twice. But if the customer stays silent, the reminder job ends the chat as "no reply" in
  the ops queue, even if the write reached the courier's system. Rare (only during a restart, such as a
  deploy); the courier's timeline shows the truth. Release check finding F4.
- **"Yesterday" is not refused.** "send it yesterday" is read as the next valid day and the bot asks
  for the slot, instead of saying yesterday is not possible. Nothing is booked without a read-back and a
  yes, so the customer sees the real date first. Release check finding F7.
- **Two "yes" messages at the same moment send the chat to the desk.** The parcel is booked once; the
  second "yes" is treated as a new request after a final outcome, so the desk is told. Confusing for the
  desk, but never a wrong or double write. Finding F8.
- **Slot hours are assumed:** morning from 9:00, afternoon from 13:00, evening from 17:00 India time. A
  slot that has started is not offered for today (decision D12). To confirm with the client.

## Sample data (local only, never committed)

The pilot pack's data files are not stored in this repository. Put them in the `data/` folder,
which git ignores:

1. Unzip the pilot pack (`dellivery_pack_v1.zip`) somewhere outside the project.
2. Create a `data` folder in the project and copy `sample_conversations.jsonl` into it
   (`ndr_events.jsonl` can go there too).
3. Replay the 300 samples through the judges' endpoints:
   `venv\Scripts\python scripts\replay_samples.py`
   (or pass another path: `... replay_samples.py C:\path\to\sample_conversations.jsonl`).

Results are recorded in `docs/eval-results.md`.

## AI usage log

_Draft written with the AI from the build history; Saras to review and correct before submission._

I built this with Claude Code (Claude Opus) as a pair programmer. The AI wrote most of the code,
tests and first drafts of the documents. I made the design decisions, reviewed each change before it
was committed, ran the checks against the sandbox, and corrected the AI where it was wrong.
Every commit is small and explained in `docs/progress-log.md`.

| Area | What the AI wrote | What I checked or decided | What I changed |
|---|---|---|---|
| Setup and data model | FastAPI skeleton, settings, tables | The data model and what personal data we keep | Store the judges' TMS key **encrypted** per conversation (the AI's first design lost it after the first call); all date rules in **Indian time**, not server time |
| TMS client | Rate limiter, retries, paging, writes | Approved the decisions list (`docs/decisions.md`) | Idempotency key must include the **write's content**; a 409 means "check the shipment"; assume the judges share our rate limit, so **fewest calls per message** |
| Sandbox findings | Practice-call scripts and notes | Ran the Sunday check myself; reviewed `docs/tms-notes.md` | — |
| Pipelines | Poller, reminder job, console login | Chose: seed first, poll every 5 minutes, reminder 30+30 (1+1 live), a reply brings the bot back, fixed desk users | — |
| Conversation rules | State machine, masking, templates, word lists | Chose: STOP opts out at once, abuse closes with no write, mask other numbers only in addresses, "never ordered" asks once | Designed the **hybrid "yes"** (word list first, model second, any new detail = change of mind); STOP must **always** write the opt-out, even after a final outcome (legal); the return check and read-back must be **one message** (2 turns, as in the samples) |
| Evaluation | Replay script for the 300 samples | Read the stub baseline (61/300) and which cases need the model | Samples stay out of the repository (`data/`, ignored) |
| Language model | OpenRouter adapter | — | — |
| Console polish | Demo-chat button, plain-English labels, timeline sentences, seconds in metrics | Asked for each one; checked that the demo uses only our sandbox key and that events still hold no message text | — |
| UI polish | WhatsApp-style chat page, console summary cards, home page hero | Asked for each one; no behaviour changes; message text still shown with textContent only | — |
| Per-brand rules | Config file, loader with checks, brand checks in the brain and chat buttons, new messages in 4 languages, console row | Chose Pepperfry instead of Wakefit for the slot rule, because every sandbox parcel is Wakefit; checked the 300-sample stub replay is unchanged | — |
| Documents | First drafts of discovery, architecture, this README | Reviewing on Saturday | — |
| Still to do myself | | Native-speaker check of the Hindi and Tamil templates; the real-model evaluation run; the live checks | |
