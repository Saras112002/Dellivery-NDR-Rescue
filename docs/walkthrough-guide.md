# Walkthrough guide (for Saras)

How to read the code before the 20-minute walkthrough, the questions a judge is most likely to ask,
and notes for the three set topics. Plain words throughout; code names are shown as they appear in
the files, since that is what you will point at.

---

## Part 1: the files, in reading order

Read them in this order: each one only uses the ones above it.

### Foundations

1. **`app/config.py`**: every setting, read from `.env` (or the host's environment).
   *Why:* one place for secrets and timers. Secret values are `SecretStr`, which prints as `**********`,
   so a key cannot leak through a log or an error page.

2. **`app/db.py`**: the database connection. Turns the Neon address into one SQLAlchemy understands, and
   checks each connection before use because Neon closes idle ones.

3. **`app/models.py`**: the six tables: `shipments`, `conversations`, `messages`, `events` (the
   timeline), `opt_outs`, `llm_usage`.
   *Why:* the conversation's stage and pending choice are stored here, so a restart loses nothing.
   We keep the customer's name, last 4 phone digits and city, never the full number or address.

4. **`app/timeutils.py`**: "today" in Indian time and the allowed re-attempt days (today to 3 days
   ahead, never Sunday).
   *Why:* the host runs on world time; between midnight and 5:30 in the morning in India the two
   disagree about the date.

5. **`app/crypto.py`**: three small tools: a one-way fingerprint of a courier-system key (used instead
   of the key), Fernet encryption of the judges' key (stored, decrypted only when calling), and a keyed
   fingerprint of a phone number (to remember an opt-out without storing the number).

### Talking to the courier's system

6. **`app/rate_limit.py`**: never more than 30 requests in any 60 seconds per key. A sliding window: it
   remembers the time of each request in the last minute.
   *Why not a token bucket:* a bucket can briefly allow 31 in a rolling minute. If the courier's system
   still says "too many requests", we pause that key for exactly as long as it says.

7. **`app/tms_client.py`**: the only code that calls the courier's system. Reads (failed-delivery
   pages, one shipment, pincode check) and the five writes.
   - Retries only temporary problems (server errors, "too many requests", timeouts): 3 tries,
     8 seconds each, 25 seconds in total.
   - **Exactly once:** each write carries a duplicate-protection key made from the tracking number,
     the action, the conversation and the write's content. If the reply is lost, it resends with the
     same key, then reads the shipment once to see whether the write already happened. Still unclear:
     `WriteUnconfirmed`, and the desk takes over. It never guesses.
   - Logs only a short fingerprint of the key, and hides pincodes in the logged address.

8. **`app/shipments.py`**: turns one failed-delivery record from the courier's system into our
   `shipments` row (used by the judges' endpoint, the poller and the console).

9. **`app/poller.py`**: every 5 minutes. The first run saves all existing failed deliveries and starts no
   chats. Later runs read page 1 (to learn the number of pages), then go backwards from the last page
   and stop at the first page holding one we already know. Usually 2 calls.
   *Why backwards:* the list is oldest first, new ones are added at the end, and closed ones drop out.

### Understanding the customer

10. **`app/masking.py`**: before any text goes to the language model, the name, phone numbers and
    pincodes become tokens like `<NAME_1>`, `<PHONE_1>`, `<PIN_1>`; other numbers too when it looks
    like an address. The real values are put back in code afterwards.
    *Why not all numbers:* "26th" and "5 baje" are needed to understand dates and times.

11. **`app/llm.py`**: the language model's one job, `understand()`: masked message in; language,
    intent (one of the 9 outcomes), details, and yes/no/change/unclear out. `Understanding.from_json`
    throws away anything not allowed. Also the stub model used in tests.

12. **`app/openrouter.py`**: the real model (Gemini Flash through OpenRouter), behind the same method.
    JSON-only answers, 8 seconds per try, one retry, then `LanguageModelUnavailable`. Asks OpenRouter to
    use only providers that keep no data. Logs tokens and rupee cost, never the text.

13. **`app/rules.py`**: the rules that live in code: STOP phrases (4 languages, filler words dropped,
    exact match), abuse words, the "clear yes" list, signs of a new detail, forbidden promises, the date
    check and the pincode shape.

14. **`app/replies.py`**: every message the bot sends, in English, Hinglish, Hindi and Tamil.
    *Why fixed templates:* what the customer confirms is exactly what gets written.

15. **`app/conversation.py`**: **the heart of it.** Read `handle()` from top to bottom: it is the
    order of checks.
    1. a person took over, or the chat is silenced → say nothing
    2. abuse → polite close, no write
    3. plain STOP → opt-out write, one confirmation, silence
    4. plain "yes" while a read-back waits → write
    5. a tapped button → exact choice, no model
    6. otherwise mask → model → put values back → rules → read-back → write after a yes.
    Then `_act()` (the write and its failure cases), `_opt_out()`, `_block_after_final()`, `on_silence()`.

### The web side

16. **`app/deps.py`**: the shared pieces every web route needs (database session, courier-system
    client, model, clock). Tests swap them for fakes.

17. **`app/eval_api.py`**: the judges' two endpoints, exact names and shapes. Start: find the failed
    delivery with the judges' key (one call), save it, store the key encrypted, send the opening.
    Message: hand it to the brain and reply only after any write is done.

18. **`app/chat.py`** and **`app/templates/chat.html`**: the customer's chat page. Date and slot
    buttons send an exact choice; the page checks for new messages every 3 seconds.

19. **`app/auth.py`**: desk sign-in from `OPS_USERS`; a cookie holding name, expiry and a signature.

20. **`app/console.py`** and its templates: the list with filters, the conversation view with the
    timeline, take over, reply, hand back, "Start a chat", and metrics.

21. **`app/metrics.py`**: the numbers on the metrics page, in one function.

22. **`app/jobs.py`**: the background jobs: the reminder check every 15 seconds and the poller.

23. **`app/main.py`**: puts it all together: logging, tables, jobs, routes, `/health`.

### Scripts and tests

24. **`scripts/pretend_tms.py`**: a pretend courier system in memory that records every write.
25. **`scripts/replay_samples.py`**: replays the 300 sample conversations through the judges' endpoints.
26. **`scripts/one_parcel.py`**: one real write on one fresh test parcel in our own sandbox.
27. **`tests/`**: 290 tests. Good ones to show: `test_tms_writes.py` (lost replies, never double-booked),
    `test_conversation.py` (every outcome, STOP versus abuse, Sunday, wrong pincode, restart),
    `test_eval_api.py` (exact shapes, the judges' key used for the write).

---

## Part 2: the 10 questions a judge is most likely to ask

**1. How do you guarantee a re-attempt is never booked twice?**
Every write has a duplicate-protection key built from the tracking number, action, conversation and the
write's content, so a retry is recognised as the same write. If the reply is lost, we resend with the same
key, then read the shipment once; if the booking is already there, we stop. If it is still unclear, the
desk takes over. Shown in `tests/test_tms_writes.py`.

**2. Why is the write's content inside the key?**
We found in the sandbox that a reused key with a different body silently returns the first result. If a
customer changes from Friday to Saturday with the same key, Saturday would be lost without any error.
With the content in the key, a changed choice gets a new key.

**3. Can the language model make a wrong write?**
No. It only suggests an intent and details. Code checks the date and pincode, reads the choice back
from a fixed template, and writes only after a clear yes, using exactly the values read back. The worst
a wrong guess can do is produce a wrong read-back, which the customer can correct.

**4. What happens when the courier's system is down or slow?**
Reads and writes retry temporary problems (3 tries, 25 seconds in total). A write that still has no clear
answer goes to the desk with an honest message to the customer ("our team will confirm"), and the
duplicate-protection key is saved for a retry. We never guess.

**5. How do you protect customers' personal data?**
Names, phone numbers and the digits of addresses are masked before the model sees anything; the model
provider is asked not to store data; our database keeps only the last 4 phone digits and a keyed
fingerprint; logs never hold phone numbers, pincodes or keys. Trade-off: street and landmark words still
reach the model, or it could not understand an address.

**6. How do you tell STOP from abuse?**
Abuse is checked first. "STOP", "band karo", "मत भेजो" → opt-out written, one confirmation, silence.
"Stop messaging me, you idiots" → polite close with the desk's contact, no write. An insult is not a
considered opt-out. Both are tested.

**7. Why poll instead of using the webhook?**
The courier system's engineer said the webhook drops events. We poll every 5 minutes and read the list
from the last page backwards, which usually costs 2 requests.

**8. How do you stay inside 30 requests a minute when the judges share your key?**
A sliding-window limiter per key, honouring "Retry-After". And fewest calls per message: one write, plus
one shipment read only when a write's reply is lost. The pincode is checked when the customer gives it,
not again at the write.

**9. What does it cost per rescued parcel?**
Measured on the 300 samples with Gemini 3.1 Flash Lite: Rs 5.45 in total, about 2 paise per
conversation, under one model call per conversation, because buttons and plain words like "yes" or
"STOP" cost nothing. That is a tiny part of the Rs 10 target; the bigger costs in a real rollout
would be WhatsApp messages and the desk's time. Every call's tokens and rupee cost are stored, and
the metrics page shows rupees per rescue. I picked Flash Lite over 3.8 Flash: 300/300 against 299/300,
and about 5 times cheaper.

**10. What would break first at real scale?**
The single process: the rate limiter and the jobs live in memory, so we can't run two copies. At scale
I would move the limiter and the job lock to the database or Redis, send messages on WhatsApp, and
add per-brand settings.

---

## Part 3: the three set topics

### A. Role-play: explaining a wrong reschedule to the ops head

*Setting:* Ritu (head of last-mile operations) calls: a courier went on Friday, but the customer says they
asked for Saturday.

**How to run the conversation**
1. **Own it, no excuses.** "Yes, that booking came from our agent. I'm sorry; the customer and the courier
   both lost time. Here is exactly what happened and what I've done."
2. **Facts from the timeline, not guesses.** Open the conversation in the console: the customer's words,
   the read-back the bot sent ("we'll deliver on Fri 25 Dec in the evening"), the customer's reply, the
   write attempt and the courier system's answer, all with times.
3. **Fix the customer first.** The desk takes over the chat (the bot stops), apologises, and books the
   right day. Our code blocks a second automatic booking after a confirmed one (to avoid contradicting
   writes), so this goes through a person, on purpose.
4. **Name the cause honestly.** The likely causes, and how the timeline tells them apart:
   - *The model misread the day,* and the customer said "yes" to a read-back with the wrong date. The
     read-back text in the timeline shows it.
   - *The customer changed their mind after confirming.* A later message in the chat shows it.
   - *"Today" near midnight:* if the courier system counts "today" in world time while we use Indian time,
     a booking made after midnight could shift by a day. This is an open question we planned to test
     (between midnight and 5:30 in the morning).
   - It was **not** a double booking: the duplicate-protection key and the check-before-retry prevent
     that, and the courier system's timeline shows one entry.
5. **Prevention, concrete.** Depending on the cause:
   - Make the read-back harder to misread, for example "tomorrow, Saturday 26 Dec, evening".
   - Accept a plain "yes" only when the read-back was the last message.
   - Settle the Indian-time versus world-time question with one test call.
   - Add a weekly check: bookings where the customer wrote again after confirming.
6. **Close with a number.** "This is 1 of N bookings this week; here is the rate, and I'll send you the
   check results on Friday."

**Phrases to avoid:** "the AI did it", "it's only one case", "the customer said yes". Do say: "our agent
booked it, here is why, here is the fix".

### B. My scoping trade-offs

| I chose | Instead of | Because | What it costs |
|---|---|---|---|
| The model only understands; code decides and writes | Letting the model drive the conversation | A wrong guess can never become a booking; easier to test and explain | Less flexible wording |
| Fixed templates in 4 languages for every rule-driven message | Model-written replies | The customer confirms exactly what gets written | Stiffer language; needs a native speaker's check |
| Web chat with buttons | WhatsApp or Telegram | Works for the judges today; buttons make dates exact and free | Not the customer's usual app |
| Polling every 5 minutes | The webhook | The webhook drops events | Up to 5 minutes before first contact |
| One process, jobs inside it | A separate worker and a queue | Simple to run on a free host and to explain | Cannot run two copies; no horizontal scaling |
| Tables created at start-up | A migration tool | Less code | Changing a table means resetting the practice database |
| Masking names, phones and address digits | Masking everything, or nothing | Legal requirement, and the model still understands addresses | Street and landmark words reach the model |
| Built all mandatory parts first | Bonus features (per-brand settings, voice) | Mandatory items count only if they work live | No bonus points yet |

One sentence to say: *"I spent my time on making the write path impossible to get wrong (exactly once,
read-back, no contradicting writes) because a wrong or double booking costs the courier money; the
channel and the extras are easy to swap later."*

### C. What I'd measure in week 1 of a real rollout

Start with a small set of brands. Every number below comes from tables we already have (timeline,
conversations, model usage) or the courier's next delivery run.

**Is it reaching people?**
- Share of failed deliveries contacted within 30 minutes (target from the brief).
- Reply rate, compared with the desk's 35%.

**Is it fixing the right things?**
- Outcome mix per failure reason and per language (re-attempt, address, prepaid, return).
- Re-attempt success on the courier's next run (target over 70%), and return rate on pilot brands
  (31% now, target under 24%) compared with the brands not in the pilot.

**Is it safe?**
- Wrong or double bookings: target zero; every desk correction is reviewed.
- Hand-overs to the desk, by reason: unserviceable pincode, unclear write, model failure, abuse, no reply.
- STOP requests honoured (opt-out written) within the same minute: 100%.

**Is it worth it?**
- Rupees per rescued parcel (target under ₹10), and the share of messages handled by code alone
  (buttons, "yes", STOP) at no model cost.
- Median time to resolve (target under 2 hours).

**What I'd do with them:** read 20 conversations a day by hand, especially hand-overs and Hindi and
Tamil chats; fix the top cause each week; only then add brands.
