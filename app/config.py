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

    # Signs CSRF tokens. Any long random string.
    secret_key: str = Field(min_length=32)
    # Fernet key that encrypts Plaid access tokens at rest.
    token_encryption_key: str

    database_url: str = "sqlite:///data/finances.db"
    backup_dir: str = "backups"

    # Development only: act as this user when no Tailscale identity header is present.
    dev_user_email: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        self.me_email = self.me_email.strip().lower()
        self.husband_email = self.husband_email.strip().lower()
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
