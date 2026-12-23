"""App settings, read from environment variables (or a local .env file)."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # "utf-8-sig" also strips the invisible BOM that Windows Notepad adds to .env.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8-sig")

    # TMS sandbox. The key here is our own; eval endpoints will pass the judges' key per call.
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""

    # SQLite file locally; on Render this is set to the Neon Postgres URL.
    database_url: str = "sqlite:///./local.db"


settings = Settings()
