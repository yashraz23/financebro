"""Settings, read from the environment or apps/api/.env (written by scripts/dev.mjs locally)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

API_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = API_DIR.parent.parent


class Settings(BaseSettings):
    # Empty values fall back to the defaults, so a copied .env.example with blanks still works.
    model_config = SettingsConfigDict(
        env_file=API_DIR / ".env", extra="ignore", env_ignore_empty=True
    )

    env: Literal["local", "test", "production"] = "local"

    # Connection used for every user request. It logs in as `api_user`, which owns no tables and
    # can only act through `set local role authenticated` (docs/DECISIONS.md D-005).
    database_url: str = "postgresql+psycopg://api_user:api_user_local_only@127.0.0.1:54322/postgres"

    # Connection that bypasses row-level security. Only demo seeding and scheduled jobs may use it;
    # tests/test_boundaries.py fails if routes/ imports it.
    admin_database_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:54322/postgres"

    supabase_url: str = "http://127.0.0.1:54321"
    # Secret key (sb_secret_...). Admin and seeding only, never sent to the browser.
    supabase_secret_key: str = Field(default="", repr=False)

    web_origin: str = "http://localhost:3000"

    # ---- AI (SPEC §4 Models, cost guard) ----
    # Never in the web app, never logged. Empty = no AI: uploads say reading isn't set up yet and
    # manual entry keeps working.
    openrouter_api_key: str = Field(default="", repr=False)
    # auto: OpenRouter when a key is set; otherwise the fake reader, but only on a local stack.
    reader_mode: Literal["auto", "openrouter", "fake", "off"] = "auto"
    screenshot_monthly_allowance: int = 40  # reads per user per calendar month (UTC)
    llm_monthly_cap_micro_usd: int = 20_000_000  # $20 for the whole app per month
    # What all demo visitors' Coach answers may cost per day (UTC): $1.
    demo_daily_cap_micro_usd: int = 1_000_000
    stored_image_cap_bytes: int = 100 * 1024 * 1024  # undeleted screenshots, app-wide
    uploads_per_minute: int = 10
    # A second key whose OpenRouter guardrail turns Safety Retention off: every role except the
    # reader (D-012) uses it. Empty = the writer and Bill Spotter don't run (templates instead).
    openrouter_api_key_strict: str = Field(default="", repr=False)

    # ---- Night Watch (SPEC §7.3, D-020) ----
    # The hourly trigger's shared secret (Supabase Cron sends it). At least 32 characters; empty
    # = the job route answers 503.
    job_token: str = Field(default="", repr=False)
    # Encryption keys for calendar links and push subscriptions: "kid:base64key,..." with 32-byte
    # keys; the first encrypts, all decrypt. Empty = those features are off (never a known key).
    secrets_keys: str = Field(default="", repr=False)
    vapid_public_key: str = ""  # base64url uncompressed P-256 point (the browser's server key)
    vapid_private_key: str = Field(default="", repr=False)  # base64 DER (PKCS#8)
    vapid_subject: str = "mailto:hello@example.com"
    email_transport: Literal["off", "smtp", "resend"] = "off"
    email_from: str = ""
    resend_api_key: str = Field(default="", repr=False)
    smtp_host: str = "127.0.0.1"
    smtp_port: int = 54325  # Mailpit in the local stack
    night_watch_writer: Literal["auto", "off"] = "auto"
    # Extra push hosts allowed in local/test only (a fake push service for tests).
    push_test_hosts: str = ""
    # fake: record pushes instead of sending them (browser tests); only against a local database.
    push_mode: Literal["auto", "fake"] = "auto"

    @property
    def database_is_local(self) -> bool:
        host = (urlsplit(self.database_url.replace("+psycopg", "")).hostname or "").lower()
        return host in {"127.0.0.1", "localhost", "::1"}

    @property
    def auth_issuer(self) -> str:
        return f"{self.supabase_url.rstrip('/')}/auth/v1"

    @property
    def jwks_url(self) -> str:
        return f"{self.auth_issuer}/.well-known/jwks.json"


@lru_cache
def get_settings() -> Settings:
    return Settings()
