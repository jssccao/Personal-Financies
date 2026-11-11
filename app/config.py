"""Settings, read from environment variables (or a local .env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "production"] = "production"

    # The only two people allowed in. Each maps to an owner value in the feed.
    me_email: str
    husband_email: str
    # How each person is labelled on pages (the dashboard has its own labels).
    me_name: str = "Me"
    husband_name: str = "Husband"

    # Signs CSRF tokens. Any long random string.
    secret_key: str = Field(min_length=32)
    # Fernet key that encrypts Plaid access tokens at rest.
    token_encryption_key: str

    database_url: str = "sqlite:///data/finances.db"
    backup_dir: str = "backups"

    # Development only: act as this user when no Tailscale identity header is present.
    dev_user_email: str | None = None

    # Plaid. Switching to production is a config change: PLAID_ENV + PLAID_SECRET.
    plaid_env: Literal["sandbox", "production"] = "sandbox"
    plaid_client_id: str | None = None
    plaid_secret: str | None = None
    # Where banks that log in on their own site (OAuth: Chase, Bank of America, ...)
    # send you back, e.g. https://ds218.tail1234.ts.net/link/oauth. Must also be
    # added under "Allowed redirect URIs" in the Plaid dashboard.
    plaid_redirect_uri: str | None = None

    # Daily automatic sync (NAS local time). Turn off with SYNC_SCHEDULE=false.
    sync_schedule: bool = True
    sync_hour: int = Field(default=5, ge=0, le=23)

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        self.me_email = self.me_email.strip().lower()
        self.husband_email = self.husband_email.strip().lower()
        # Forgive stray spaces or quotes pasted into .env around Plaid values.
        for name in ("plaid_client_id", "plaid_secret", "plaid_redirect_uri"):
            v = getattr(self, name)
            if v is not None:
                v = v.strip().strip("'\"").strip()
                setattr(self, name, v or None)
        if self.me_email == self.husband_email:
            raise ValueError("ME_EMAIL and HUSBAND_EMAIL must be different")
        if self.dev_user_email:
            if self.app_env != "development":
                raise ValueError("DEV_USER_EMAIL is only allowed when APP_ENV=development")
            self.dev_user_email = self.dev_user_email.strip().lower()
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def plaid_configured(self) -> bool:
        return bool(self.plaid_client_id and self.plaid_secret)

    @property
    def plaid_base_url(self) -> str:
        return f"https://{self.plaid_env}.plaid.com"

    def person_for(self, email: str) -> str | None:
        """Map an email to 'me' or 'husband'; None if it isn't one of the two."""
        email = email.strip().lower()
        if email == self.me_email:
            return "me"
        if email == self.husband_email:
            return "husband"
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
