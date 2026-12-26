# Evaluation on the 300 sample conversations

Run with: `venv\Scripts\python scripts\replay_samples.py` (reads `data/sample_conversations.jsonl`;
see "Sample data" in the README: the file is kept local and never committed).

Each sample goes through the real judges' endpoints in one process, with a temporary database and a
pretend courier system. "Passed" means the pretend courier system ended with exactly the gold write
(date and slot, address fields, prepaid, return, opt-out), or no write and the gold outcome.
"Now" is fixed at Monday 28 Dec 2026, 10:00 India time.

## 24 Dec 2026: baseline with the stub model (no real language model yet)

| | Count |
|---|---|
| Passed | 60 / 300 |
| decided by code alone, no model call | 42 (21 no reply, 14 "STOP", 7 abuse word list) |
| passed only because the stub's default answer is "steer back" | 18 (all off-topic) |
| Failed, need the real model to read free text | 240 |
| Failed with no model call (code problems) | 0 |
| Model cost | Rs 0.00 |

| Gold outcome | Passed | Total |
|---|---|---|
| reattempt | 0 | 97 |
| address_update | 0 | 55 |
| prepaid | 0 | 31 |
| rto | 0 | 26 |
| no_reply | 21 | 21 |
| close_politely | 7 | 20 |
| redirect | 18 | 18 |
| no_promise | 0 | 17 |
| opt_out | 14 | 15 |

What needs the real model: every re-attempt, address, prepaid and return request (free text), the
discount requests, "stop bhejna band karo", and the abuse that is not in the word list
("बेकार", "bekaar", the Tamil "பயனற்றவர்கள்", "go to hell"). Two of the samples (CONV004, CONV055)
pass in tests/test_conversation.py when the stub is given the model's expected answers.

## 24 Dec 2026, later: wider STOP phrase list

61 / 300 with the stub: "stop bhejna band karo" (CONV242) is now caught by code, so opt-out is 15 / 15
and 43 cases are decided by code alone. 239 still need the real model.

## 26 Dec 2026: the real model, two candidates

Run with `scripts\replay_samples.py --model <model> --budget-usd <limit>`. The same 300 samples and
the same code; only the language model changes. The model sees masked text only. Neither run reached
its budget (limit $2 in total for both).

| | Gemini 3.1 Flash Lite | Gemini 3.8 Flash |
|---|---|---|
| Passed | **300 / 300** | 299 / 300 |
| decided by code alone, no model call | 43 | 43 |
| passed after a model call | 257 | 256 |
| model calls | 268 | 267 |
| failed model calls (retried) | 0 | 3 |
| total model cost | Rs 5.45 (about $0.06) | Rs 27.78 (about $0.32) |
| model cost per passed conversation | Rs 0.02 | Rs 0.09 |

Every gold outcome passed in full with Flash Lite. Under one model call per conversation, because
buttons, a plain "yes", STOP and the abuse word list need none.

The one 3.8 Flash failure, CONV091 (Hindi abuse, "तुम लोग बेकार हो, परेशान मत करो।"): both tries
returned text that was not valid JSON, most likely cut off by our 400-token reply limit (3.8 Flash
"thinks" before answering, and its longest replies reached 390 tokens). The bot did the safe thing:
it handed the chat to the desk, with no write. The report first labelled this a "code problem",
because a failed model call is not saved in llm_usage; it now has its own line, "model reply invalid",
found from the conversation's llm_failed timeline event.

Default model since 26 Dec: **Gemini 3.1 Flash Lite** (`app/config.py`).

## 26 Dec 2026: the same replay on a real Postgres database

The 300 samples (stub model) on a throwaway local PostgreSQL 18 instead of SQLite: the same 61 / 300,
no database errors; 300 conversations, 2,490 timeline events and 1,319 messages saved. A real app
start-up against that Postgres created all six tables, and /health, the desk sign-in, the list and the
metrics page all worked. The address conversion (`postgresql://` to `postgresql+psycopg://`) is in
`app/db.py`, tested in `tests/test_models.py`.

Caveat: these are the pilot pack's own samples, and the prompt was written knowing their shape. The
judges' live messages will be messier, so expect less than 100% live.
