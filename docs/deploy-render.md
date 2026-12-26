# Deploying on Render

One web service on Render, a Postgres database on Neon, and an outside pinger. The app runs its
background jobs (reminders every 15 seconds, the poller every 5 minutes) inside the web process, so
there is **no separate worker** and there must only ever be **one copy** of the app (decision C14:
the rate limiter and the jobs live in that one process).

## 1. Database (Neon)

1. Create a free Neon project (region: Singapore or Mumbai, close to Render's Singapore region).
2. Copy its connection string, e.g. `postgresql://user:password@ep-xxx.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
   The app adds the `psycopg` driver part itself (`app/db.py`).
3. Tables are created when the app starts. Nothing to run by hand.

Do not use SQLite on Render: its disk is wiped on every deploy and restart, which would lose every
conversation and the judges' stored keys.

## 2. Web service (Render)

New > Web Service > connect the GitHub repository `Saras112002/Dellivery-NDR-Rescue`, branch `main`.

| Setting | Value |
|---|---|
| Runtime | Python |
| Region | Singapore |
| Build command | `pip install -r requirements.txt` |
| Start command | `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips='*'` |
| Health check path | `/health` |
| Instances | 1 (no autoscaling, no second instance) |
| Auto-deploy | On commit to `main` |

Why the start command looks like this:
- `--workers 1`: exactly one process (C14). Two would mean two rate limiters and two reminder jobs.
- `--port $PORT`: Render chooses the port.
- `--proxy-headers --forwarded-allow-ips='*'`: Render's proxy handles HTTPS; this lets the app see
  that the visitor used HTTPS, so the console's sign-in cookie is marked "secure".

## 3. Environment variables

Set these under the service's **Environment** tab. Never commit any of them.

| Variable | Live value | Notes |
|---|---|---|
| `PYTHON_VERSION` | `3.12.3` | The version the tests run on. |
| `DATABASE_URL` | the Neon connection string | Required. Without it the app falls back to SQLite, which Render wipes. |
| `TMS_BASE_URL` | `https://d2fx6o52qv8n2b.cloudfront.net` | The portal's host (the pack's README host did not load). |
| `TMS_API_KEY` | our own sandbox key (`tms_...`) | Used by the poller and the console's "Start a chat". The judges' keys arrive per conversation. |
| `KEY_ENCRYPTION_SECRET` | a **new** Fernet key, different from your local one | Generate: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. **Never change it after go-live:** stored judges' keys, phone fingerprints (opt-outs) and console sessions all depend on it. |
| `EVAL_HOOKS_ENABLED` | `true` | Turns on `/api/eval/...` for the judges. |
| `OPS_USERS` | e.g. `asha:<password>,ravi:<password>` | Desk logins. They go in the README for the judges, so use passwords you use nowhere else. |
| `OPS_CONTACT` | e.g. `our support team on 1800-000-0000` | Quoted to customers in the close, STOP and hand-over messages. |
| `REMINDER_AFTER_MIN` | `1` | Demo value (real world: 30). Judges will not wait 30 minutes. |
| `OPS_QUEUE_AFTER_MIN` | `1` | Demo value (real world: 30). |
| `JOBS_ENABLED` | `true` | Reminders (and the poller, if on) run inside the app. |
| `POLLER_ENABLED` | `true` | The first run saves about 2,000 existing failed deliveries (about a minute), then only new ones start chats. |
| `POLL_EVERY_MIN` | `5` | Decision B2. |

| `OPENROUTER_API_KEY` | your OpenRouter key | Without it the bot understands buttons and the code word lists only. |
| `OPENROUTER_MODEL` | the chosen model (see `docs/eval-results.md`) | Default in code: `google/gemini-3.1-flash-lite` ($0.25 in, $1.50 out per million tokens). |
| `LLM_INPUT_USD_PER_MILLION`, `LLM_OUTPUT_USD_PER_MILLION` | the chosen model's prices | Only used if OpenRouter does not return the cost. |

Database: on Neon's "Connect" box, turn connection pooling **off** and copy the direct connection
string. The app is one process with its own small connection pool.

## 4. Keep it awake (until 31 January)

Render's free web services sleep after about 15 minutes without visits. While asleep, the judges'
first request would time out and the reminder and poller jobs would stop.

- Create a free monitor (UptimeRobot, cron-job.org or similar) that requests
  `https://<your-service>.onrender.com/health` **every 5 minutes**.
- Leave it running until 31 January.

## 5. Check after each deploy

1. `https://<service>/health` returns `{"status": "ok"}`.
2. Render's logs show `Background jobs started: reminders every 15 seconds; poller every 5 minutes`.
3. After the first poller run, the logs show `Poller first run: saved ... existing NDRs`.
4. `/console/login` signs in with a desk user; `/console/metrics` loads.
5. Start a conversation with the judges' endpoint using our own key and a test parcel from
   `scripts/one_parcel.py` (or the console's "Start a chat"), then open `/chat/<id>` and book a
   delivery with the buttons.
6. The logs contain no phone numbers, pincodes or keys (the client logs `/v1/pincodes/<pincode>`
   and only the first 8 characters of a key's fingerprint).
