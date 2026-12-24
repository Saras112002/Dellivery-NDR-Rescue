# Architecture

One FastAPI app, one process, one Postgres database. The courier system (TMS) stays the source of
truth; we keep a snapshot of each failed delivery (NDR), the conversation, and a timeline of every step.

**Core rule:** the language model never decides a TMS write. It turns a masked customer message into
structured data. Code checks it against the business rules, reads the choice back from a fixed
template, and writes to the TMS only after a clear "yes", exactly once.

## Diagram

```mermaid
flowchart LR
    TMS[(TMS sandbox)]
    subgraph App["FastAPI app (one process)"]
        Poller["Poller<br/>every 5 min<br/>app/poller.py"]
        Reminders["Reminder job<br/>every 15 s<br/>app/jobs.py"]
        Brain["Conversation brain<br/>rules + state machine<br/>app/conversation.py"]
        Client["TMS client<br/>rate limit, retries,<br/>exactly-once writes<br/>app/tms_client.py"]
        Mask["Masking<br/>app/masking.py"]
        Eval["Judges' endpoints<br/>/api/eval/..."]
        Chat["Web chat<br/>/chat/{id}"]
        Console["Ops console<br/>/console"]
    end
    LLM["Gemini Flash<br/>via OpenRouter"]
    DB[(Postgres<br/>shipments, conversations,<br/>messages, events, usage)]
    Customer((Customer))
    Judge((Judges' tests))
    Desk((Ops desk))

    TMS -- "NDR list (read)" --> Client
    Client -- "one write, with idempotency key" --> TMS
    Poller --> Client
    Poller --> Brain
    Customer <--> Chat --> Brain
    Judge <--> Eval --> Brain
    Reminders --> Brain
    Brain -- "masked text only" --> Mask --> LLM
    LLM -- "JSON: intent, details" --> Brain
    Brain --> Client
    Brain <--> DB
    Desk <--> Console <--> DB
```

## One customer message, step by step

1. **Who decides.** If a person on the desk has taken over, or the chat was closed (opt-out, abuse),
   the bot stays silent. A chat in the ops queue resumes only if it went there for "no reply" or a
   model failure.
2. **Code first.** Abuse words → polite close, no write. A plain STOP phrase (4 languages) → opt-out
   write, one confirmation, silence. A plain "yes" while a read-back waits → write, no model call.
   A tapped date or slot button → an exact choice, no model call.
3. **Masking.** Name, phone numbers and pincodes (and other numbers in an address) become tokens such
   as `<PIN_1>` before anything leaves the app.
4. **Model.** One call returns language, intent (one of the 9 outcomes), details and, during a read-back,
   yes / no / change / unclear. Tokens are restored in code afterwards.
5. **Rules in code.** Dates: today to 3 days ahead in Indian time, never Sunday, otherwise offer valid
   days. Pincode: shape, then the TMS check (invalid → ask again; not served → desk, no write).
   Returns: one message that is both the gentle check and the read-back. No refunds, discounts or
   free delivery. No delivery write after a final outcome (return, opt-out, confirmed re-attempt).
6. **Read-back** from a fixed template in English, Hinglish, Hindi or Tamil. Only a clear "yes" writes,
   with exactly the values read back.
7. **Write, exactly once.** The idempotency key is a hash of tracking number, action, conversation and
   the write's content. On a timeout or server error: resend with the same key, then read the shipment
   once to see whether it already applied. Still unclear → the desk, never a guess.
8. **Timeline.** Every step above is an `events` row; every bubble a `messages` row; every model call an
   `llm_usage` row with tokens and rupee cost.

## Data model

| Table | What one row is | Key fields |
|---|---|---|
| `shipments` | A snapshot of one NDR, per TMS key | `tenant_ref` (hash of the key), `awb` (unique together), brand, reason, attempt, COD amount, customer name, last 4 phone digits, keyed phone hash, preferred language, city, first seen |
| `conversations` | One chat about one shipment | `id` (random, used in the chat link), status (active, resolved, ops_queue, closed, opted_out), state (opening … closed), pending choice (JSON), final outcome, ops reason, silenced, outcome and its fields, assigned to (bot or a desk user), the judges' TMS key **encrypted**, reminder and resolve times |
| `messages` | One chat bubble | conversation, sender (customer, bot, agent), text, time |
| `events` | One step on the timeline | shipment, conversation, type (ndr_seen, llm_call, tms_write_attempt, tms_write_ok, takeover…), detail JSON with codes and counts only, never a phone number, address or key |
| `opt_outs` | A customer who said STOP | tenant, keyed phone hash (never the number), tracking number |
| `llm_usage` | One model call | conversation, model, prompt and completion tokens, cost in rupees |

The full phone number and street address never enter our database; they stay in the TMS.

## Trade-offs

| Choice | Why | What it costs |
|---|---|---|
| The model only understands; code decides and writes | A wrong guess can never become a TMS write | More code for rules; the model's flexibility is limited to understanding |
| Fixed templates for every rule-driven message | What the customer confirms is exactly what gets written | Less natural wording; Hindi and Tamil need a native speaker's check |
| Masking before the model | Legal: no phone numbers or addresses in outside AI logs | Street and landmark words still go to the model, or it could not understand an address |
| Idempotency key includes the write's content | The TMS silently ignores a reused key with a new body; a changed choice must not be lost | None found |
| Check the shipment before retrying an unclear write | The TMS sometimes saves a write but loses the reply | One extra read, only when a reply is lost |
| Polling every 5 minutes instead of the webhook | The webhook drops events | Up to 5 minutes before first contact |
| Read the NDR list from the last page backwards | The list is oldest first and closed NDRs drop out | Relies on new NDRs always being appended |
| Fewest TMS calls per message | The judges' tests share the 30-a-minute limit on their key | We do not re-read a shipment after a write that reported success |
| One process; jobs and rate limiter in memory | Simple to run and explain | Must never run two copies (decision C14); no horizontal scaling |
| Tables created at start-up, no migrations | Less code | Changing a table means resetting the practice database |
| The judges' key stored encrypted in the database | Later messages don't include it, and it survives a restart | We hold a secret, so it is Fernet-encrypted and never logged |
| Web chat instead of WhatsApp | Works for the pilot and the judges without a business account | Not the customer's usual app |
| Buttons for date and slot skip the model | Exact, free and fast; works even if the model is down | Typed messages still need the model |
| Model failure → desk, then retry on the next message | The customer gets an honest reply, nothing is guessed | A person may need to step in while the model is down |

## Assumptions

- The judges allow about 30 seconds per request; our TMS budget is 25 seconds per call.
- "No reply" is tested through our reminder job, since the judges' endpoint waits for each answer.
- The TMS counts "today" in Indian time (not yet confirmed: only visible between 00:00 and 05:30 IST).
