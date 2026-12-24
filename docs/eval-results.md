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
