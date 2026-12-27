# Decisions log

Every design decision so far, why it was made, and what is still unknown.
Statuses: **Decided** (agreed), **Built** (in the code), **Unknown** (still to find out).
Last updated: 24 December 2026.

## A. Project setup (built)

| # | Decision | Why |
|---|---|---|
| A1 | FastAPI, SQLAlchemy, httpx and pytest; Jinja templates with a little plain JavaScript; no React. | Boring, readable, and quick to explain. |
| A2 | Exact package versions pinned in `requirements.txt`. | The live server installs exactly what was tested. |
| A3 | Settings are read from `.env`; the invisible marker that Windows Notepad adds at the start of the file is handled. | The access key loads correctly on Windows. |
| A4 | Secret settings print as `**********`. | Keys cannot leak through logs or error messages. |
| A5 | Tables are created when the app starts; no migration tool. | Less code to explain. **Trade-off:** adding a column later means resetting the practice database. |
| A6 | A shipment is unique by (fingerprint of the access key, tracking number). | Every access key has its own copy of the same 2,000 tracking numbers. |
| A7 | We store only the customer's name, the last 4 phone digits and the city. The full phone number and address stay in the courier's system. | Privacy. |
| A8 | Conversation numbers are random and cannot be guessed. | They appear in the public chat link. |
| A9 | Opt-outs store a fingerprint of the phone number, never the number. | Privacy. |
| A10 | No "brand settings" table yet. | It belongs to the bonus work. |
| A11 | The judges' access key is stored **encrypted** with each conversation, decrypted only at the moment of a call, never logged. | Later messages from the judges do not include the key, but writing back needs it. Survives a restart. |
| A12 | All date rules use **Indian time** (Asia/Kolkata), not the server's clock. | The hosting server runs on world standard time; near midnight the two disagree about "today". |
| A13 | Tests stay in the repository. | They show the code was tested and count towards the engineering score. |

## B. Pipelines and workflows (decided, not built yet)

| # | Decision |
|---|---|
| B1 | **First run of the poller:** save all 2,000 existing failed deliveries; start conversations only for new ones. The console gets a "start chat" button. |
| B2 | **The poller checks every 5 minutes.** |
| B3 | **One language-model call per customer message**, returning structured data (language, intent, details, a draft reply). Our code checks everything. The read-back the customer confirms comes from **fixed templates in 4 languages**, so it is always exact. |
| B4 | **A write that fails and cannot be confirmed:** the conversation goes to the ops queue, the timeline records it, the customer hears "our team will confirm shortly", and a background job retries later with the **same** duplicate-protection key. |
| B5 | **GitHub runs the tests on every push.** |
| B6 | **Desk login:** 2 or 3 fixed users from the settings; a takeover records who took over. |
| B7 | **Reminder timers:** one reminder 30 minutes after the bot's last message, then the ops queue 30 minutes after that. On the live demo both are **1 minute**. Both come from the settings. |
| B8 | The reminder job checks every 15 seconds, so 1-minute timers are accurate. |
| B9 | **A customer reply brings the bot back from the ops queue, unless a human has taken over.** Protects a judge who pauses between messages. |
| B10 | **Retries:** at most 3 tries; each try gives up after 8 seconds; each call has a 25-second budget in total, leaving room for our own work within 30 seconds per request. |

## C. Client for the courier's system (decided, building next)

| # | Decision | Why |
|---|---|---|
| C1 | **A sliding-window rate limiter** (never more than 30 requests in any 60 seconds per access key) instead of a token bucket. If the server still says "too many requests", wait exactly as long as it says, and pause that key for every caller. | A token bucket can briefly allow 31 requests in a rolling minute. |
| C2 | See B10: 8 seconds per try, 25 seconds per call. | Fits 30 seconds per request. |
| C3 | **Retry only temporary problems:** server errors (500 to 599), "too many requests" (429), timeouts and dropped connections. Never retry "bad request" (400) or "not found" (404). **A "conflict" (409) on a repeated duplicate-protection key means "check the shipment", not failure.** | Retrying a real answer changes nothing. A 409 on a repeat usually means the first attempt already arrived. |
| C4 | **An unclear write is checked before it is retried:** read the shipment once; if the change is already there, treat it as done and do not send again. | Avoids double bookings when the courier's system saves a write but loses its reply. |
| C5 | **Duplicate-protection key** = fingerprint of tracking number + action + conversation number + **the write's content** (date and slot, or the address fields). | The same write always has the same key, even after a restart; a **changed choice** gets a new key, so it is not mistaken for a repeat. |
| C6 | The address-write method checks the pincode first and refuses an invalid or undeliverable one, saying which. | The rule cannot be skipped by mistake. |
| C7 | The failed-delivery list is read one page at a time, with a limit of 100 pages. | The poller can stop early; a broken server cannot trap it in a loop. |
| C8 | Practice calls to **our own** sandbox to learn what the write replies look like; results go into `docs/tms-notes.md`. | Several unknowns in section D need a real answer. |
| C9 | Reading and writing are both built in this round. | Time allows. |
| C10 | Code keeps the short names from the courier's documentation (`TmsClient`, `awb`). | They match the documentation and the judges' endpoint names. |
| C12 | **No contradicting writes:** one confirmed delivery outcome per conversation, and no delivery write (re-attempt, address, prepaid, send back) after a final outcome. Opt-out is not a delivery write and is always sent (G1, changed 24 Dec). Found 23 Dec. | The courier's system accepted a re-attempt on a shipment already being sent back, and flipped it back. It does not protect itself, so our code must. |
| C13 | **The poller finds new failed deliveries by reading from the last page backwards** until a page holds only ones we have already seen. Found 23 Dec. | The list is oldest first, and finished shipments drop out of it, so page positions shift. |
| C14 | **Run one copy of the app** (one server process, one worker). Found 23 Dec. | The rate limiter lives in the app's memory. A second program using the same key in the same minute got a real "too many requests" (429), because neither knew about the other's requests. |
| C11 | **Assume the judges' tests share the 30-per-minute limit on their key. Use as few calls as possible per customer message:** one write, plus one shipment read only when the write is unclear. No "just in case" reads. The pincode check happens when the customer gives the pincode, not when they confirm. | Every call we make uses the judges' budget too. Our limiter cannot see their calls, so "too many requests" replies are handled as in C1. |

## G. Conversation brain (decided 24 December)

| # | Decision | Why |
|---|---|---|
| G1 | **STOP without abuse** ("STOP", "please stop messaging me", "band karo", "நிறுத்து"): opt out straight away, send ONE confirmation, then never reply again. A short exact STOP phrase is caught by a code list without calling the model; other wordings come from the model's `opt_out` intent. **The opt-out is always written to the TMS, even after a final outcome** (changed 24 Dec): legal requires it, and it does not change the delivery, which stays the conversation's outcome. | The customer asked us to stop; asking "are you sure?" is one message too many. |
| G2 | **Abuse wins over STOP.** If a message is abusive ("stop messaging me, you idiots", "stop wasting my time"), it is a polite close with the ops contact, **no write**, and the bot stays silent in that conversation. The desk can reopen it from the console. Detected by a code word list or the model's `close_politely` intent. | The brief says abuse means close politely with no write-back; an insult is not a considered opt-out. |
| G3 | **Masking:** always hide the customer's name, phone numbers and 6-digit pincodes. Hide other numbers only in an address context (we asked for an address, or the message has address words such as flat, house, plot, floor, road, nagar, sector, gali, makaan). | "Flat 12" must be hidden, but "26th" and "5 baje" are needed to understand dates and slots. |
| G4 | **Return to brand:** any return request (including "I never ordered this") gets ONE message that is both the gentle check and the read-back; a clear yes writes the return. So "I never ordered this" then "Yes, correct" is 2 customer turns, as in the samples (changed 24 Dec). | Ask once, never argue, and still "always read back and get a yes". |
| G5 | **Final outcomes** are return to brand, opt-out and a confirmed re-attempt. An address change or prepaid switch is a step: a re-attempt may follow it in the same conversation. After a final outcome, any further delivery write request goes to the ops queue with no write (C12); an opt-out is still written (G1). | Fix-then-re-deliver is the normal rescue; contradicting writes are blocked because the TMS does not block them. |
| G6 | **Clear "yes" (hybrid):** code first checks a short word list per language (yes, ok, correct, haan, sahi hai, theek hai, हाँ, सही है, ஆம், சரி ...). Anything else goes to the model, which classifies it as yes, change of mind, no or unclear. If the model says yes but the message holds any new detail (a date, day, slot or address), it is a change of mind, not a yes. **Code makes the final call, and the write always uses the values from the read-back.** | The model helps with phrasing like "sure, go ahead bhai", but never decides a write. |
| G7 | **Pincode:** not valid means ask again. Valid but not served: **ask again once; a second undeliverable pincode in the same conversation goes to the ops queue**, no write (changed 27 Dec; before, the first one went straight to the desk). | CLAUDE.md says "if it isn't serviceable, ask again"; release check 11 found that the desk hand-over ignored the customer's corrected pincode. One retry, so a customer outside our area isn't asked forever. |
| G8 | **The model's draft reply** is used only for free conversation (steering an off-topic message back) and only after a code filter removes any refund, discount or free-delivery promise. Every rule-driven message (opening, questions, read-back, confirmations) comes from fixed templates. | What the customer is told about their delivery is always exact. |
| G9 | **The conversation's state is stored in the database** (`state`, the pending choice, whether the return check was asked, the final outcome, why it went to ops), so a restart loses nothing. | The judges' messages may arrive across a restart. |
| G10 | **B9 (a reply brings the bot back from the ops queue)** applies only when the reason was no reply, or the language model failed (`model_unavailable`, added 24 Dec: the stage and pending choice are kept, so the next message simply tries again). Chats sent to ops for an unserviceable pincode, an unconfirmed write or a blocked second write stay with the desk. | Those need a human; the bot must not undo the hand-over. |
| G11 | **"Stop messaging me, but I want the parcel on Monday" is a re-attempt, not an opt-out** (decided 27 Dec). The customer still wants the delivery; the bot books it with the usual read-back and yes. A plain STOP is still an opt-out (G1). | Found 26 Dec in the messy-message test; opting out would lose a parcel the customer wants. |
| G12 | **Opt-out scope** (decided 27 Dec). For customers the poller finds (real customers), a STOP covers every parcel with that phone (A9, unchanged). For conversations the judges start through `/api/eval/conversations`, only a STOP on **that same parcel** blocks the opening. The same per-parcel rule applies to chats started from the console ("Start a chat" and "Start a demo chat"), which are sandbox test parcels too (added 27 Dec, found live on the demo button). A STOP on any parcel always silences its own chat and is always written (G1). | Release check 12, found live: the sandbox gives every test parcel the same phone, so one STOP test silenced every later judge conversation on that key. |
| G13 | **Per-brand rules** (decided 27 Dec). `app/brand_config.json` holds a default (every action, every slot) and overrides per brand; `app/brands.py` loads and checks it at startup. A disallowed action is never offered (the cash-not-ready opening drops the online offer), is explained politely with the allowed options when asked for, and is checked again just before any write. A disallowed slot is left out of the opening, the questions and the chat buttons, and refused with the brand's slots. Demo overrides: **Nykaa** has no switch to prepaid; **Pepperfry** (furniture) delivers afternoon or evening only. Both are brands that appear in neither the judges' data nor the sandbox; every brand in `ndr_events.jsonl` (The Souled Store, Bombay Shaving Co, boAt, Lenskart Lite, Sugar Cosmetics, Snitch, Wakefit, Bewakoof, Plum, Mamaearth) keeps the default rules, and a test checks that. Only prepaid can be turned off, because re-attempt, address and return are offered in the opening messages; every brand keeps the evening slot, so today is never offered without a slot of its own. Restricted brands never get the model's free-text reply, which does not know their rules. **Tone skipped:** the greetings are fixed per-language templates, so a formal tone would mean new templates in four languages, not a one-line change. | Any rule on a brand the judges can test changes their expected outcomes. Wakefit was the brief's example, but the sandbox gives every test parcel, very likely the judges' too, the brand Wakefit: a no-morning rule there would refuse their "morning" tests and fail their write checks. Lenskart Lite (first choice for no prepaid) has 201 parcels in `ndr_events.jsonl`, so it moved to Nykaa (changed 27 Dec). The offline stub replay of the 300 samples is unchanged (61/300, identical output), since no sample brand has rules. |

## D. Unknown (still to find out)

| # | Question | How |
|---|---|---|
| D1 | ~~Newest first?~~ **Answered 23 Dec: oldest first; new ones appear at the end of the last page.** | See `docs/tms-notes.md`. |
| D2 | ~~Write replies?~~ **Answered: 200 with a short shipment summary.** | See `docs/tms-notes.md`. |
| D3 | Repeated key: **answered: the original result comes back, even if the body differs (silently).** How long keys are remembered: **still unknown.** | Practice calls. |
| D4 | ~~Status after "send back to brand"?~~ **Answered: `RTO_CONFIRMED`.** Prepaid shows `PREPAID_PENDING`. | See `docs/tms-notes.md`. |
| D5 | ~~Error format?~~ **Answered: `{"error": {"code", "message"}}`; validation errors are 422.** | See `docs/tms-notes.md`. |
| D6 | ~~Default page size?~~ **Answered: 50.** | |
| D7 | ~~Valid but not deliverable?~~ **Answered: yes, common (for example 560001).** | See `docs/tms-notes.md`. |
| D10 | ~~Does the courier's system itself reject a Sunday inside the window?~~ **Answered 24 Dec: yes, 422 `SUNDAY`.** We still check Sundays ourselves before the read-back; the refusal is a backstop. | See `docs/tms-notes.md`. |
| D11 | Does the courier's system count "today" in Indian time or world standard time? | Practice call between 00:00 and 05:30 Indian time, when the two dates differ. |
| D8 | Do the judges allow 30 seconds per request? | **Assumed.** |
| D9 | How do the judges test "no reply", given their endpoint waits for each answer? | Not stated. **Assumption** to note in the architecture document. |
| D12 | When do the slots start? The brief names morning, afternoon and evening but gives no hours. | **Assumed (27 Dec): morning 9:00, afternoon 13:00, evening 17:00 India time.** Once a slot has started it cannot be booked for today, and only open slots are offered; at 17:00 today drops out of the offered days. Checked again at the write, in case a slot starts between the read-back and the yes. To confirm with the client. Found 26 Dec: "tonight at 9" at 10:17 PM was read back for that same evening. |

## E. Still to set up (owner: Saras)

| # | Task | When |
|---|---|---|
| E1 | Choose hosting: free Render with free Neon, or paid Railway. | Before Saturday. |
| E2 | On the host, set the database address, `TMS_API_KEY`, `PYTHON_VERSION=3.12.3`, the reminder timers at 1 minute, and a **different** `KEY_ENCRYPTION_SECRET` that never changes afterwards. | When deploying. |
| E3 | If Render: an uptime pinger every 5 minutes until 31 January. | When deploying. |
| E4 | Connect the host to the repository's new name, `Saras112002/Dellivery-NDR-Rescue`. | When deploying. |
| E5 | An access key for the language-model service (OpenRouter). | Before Thursday's conversation work. |

## F. Trade-offs to explain in the walkthrough

- **Encrypted key in the database rather than in memory:** survives restarts, at the cost of storing a secret, which is why it is encrypted.
- **Tables created at startup rather than migrations:** less code, but changing a table means resetting the practice database.
- **Street and landmark words still reach the language model:** hiding them would stop it understanding the address. Names, phone numbers and the digits in addresses are hidden.
- **Fixed templates for the read-back:** what the customer confirms is exactly what gets written.
- **Sliding window over token bucket:** never over the limit in any rolling minute.
- **Content inside the duplicate-protection key:** a customer who changes their mind gets their new choice written; an identical repeat is never written twice.
- **Fewest calls per message:** protects the judges' shared 30-per-minute budget, at the cost of not double-checking a write that reported success.
