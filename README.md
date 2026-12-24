# Dellivery-NDR-Rescue
AI agent that rescues failed COD deliveries: chats with customers in English, Hindi, Hinglish and Tamil, and writes fixes back to the courier's TMS exactly once.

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

## Deploying

See `docs/deploy-render.md`: start command, one worker, health check path, and every environment
variable to set on Render.
