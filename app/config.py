"""App settings, read from environment variables (or a local .env file)."""
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # "utf-8-sig" also strips the invisible BOM that Windows Notepad adds to .env.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8-sig")

    # TMS sandbox. The key here is our own; eval endpoints will pass the judges' key per call.
    # SecretStr prints as '**********', so a key can't leak through a log or an error message.
    # Read the real value with .get_secret_value(), only at the moment it is needed.
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: SecretStr = SecretStr("")

    # Fernet key used to encrypt TMS API keys we store (see app/crypto.py).
    key_encryption_secret: SecretStr = SecretStr("")

    # How customers reach a human, quoted in the close, STOP and hand-over messages.
    ops_contact: str = "our support team on 1800-000-0000"

    # Reminder timers (B7): one reminder this many minutes after the bot's last message, then the ops
    # queue this many minutes after that. Real-world values below; the live demo uses 1 and 1.
    reminder_after_min: float = 30
    ops_queue_after_min: float = 30
    # Background jobs (reminders every 15 seconds, and the poller if enabled) run inside the app.
    jobs_enabled: bool = True

    # The poller (B1, B2, C13): reads OUR sandbox's failed-delivery list with TMS_API_KEY every few
    # minutes and starts a chat for each new one. Off by default so tests and local runs never call out.
    poller_enabled: bool = False
    poll_every_min: float = 5

    # The real language model (app/openrouter.py). Without a key, the stub is used (buttons and word
    # lists still work; free text does not). Prices are OpenRouter's listing, used only if a reply
    # has no cost; USD_TO_INR is approximate, for the rupees-per-rescue metric.
    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_model: str = "google/gemini-3.1-flash-lite"  # chosen 26 Dec, docs/eval-results.md
    llm_input_usd_per_million: float = 0.25
    llm_output_usd_per_million: float = 1.50
    usd_to_inr: float = 86.0

    # Desk users for the ops console (B6): "name:password,name:password". Names: letters, digits, _ or -.
    ops_users: SecretStr = SecretStr("")

    # Turns on the two judges' endpoints under /api/eval (app/eval_api.py). Off by default.
    eval_hooks_enabled: bool = False

    # SQLite file locally; on Render this is set to the Neon Postgres URL.
    database_url: str = "sqlite:///./local.db"


settings = Settings()
