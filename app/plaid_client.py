"""A small client for Plaid's REST API (https://plaid.com/docs/api/).

Read-only use only: link, accounts, transactions, investments, liabilities.
Access tokens never leave the server, and errors are redacted before they're
logged or stored.
"""

import logging
import random
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.redact import redact

log = logging.getLogger(__name__)

# Errors that mean the person has to log in to their bank again (Link update mode).
REAUTH_CODES = {
    "ITEM_LOGIN_REQUIRED",
    "PENDING_EXPIRATION",
    "PENDING_DISCONNECT",
    "ACCESS_NOT_GRANTED",
    "NO_ACCOUNTS",
    "INVALID_CREDENTIALS",
    "INVALID_MFA",
    "USER_SETUP_REQUIRED",
}
RETRY_CODES = {"RATE_LIMIT_EXCEEDED", "INTERNAL_SERVER_ERROR", "PLANNED_MAINTENANCE", "INSTITUTION_DOWN",
               "INSTITUTION_NOT_RESPONDING", "INSTITUTION_NOT_AVAILABLE"}


class PlaidError(Exception):
    def __init__(self, status: int, error_type: str, error_code: str, message: str, request_id: str | None = None):
        self.status = status
        self.error_type = error_type
        self.error_code = error_code
        self.message = redact(message)
        self.request_id = request_id
        super().__init__(f"{error_code}: {self.message}")

    @property
    def needs_reauth(self) -> bool:
        return self.error_code in REAUTH_CODES

    @property
    def retryable(self) -> bool:
        return self.status == 429 or self.status >= 500 or self.error_code in RETRY_CODES


# What each "Link" button asks for. `products` must be supported by the institution;
# `optional_products` are added when the institution supports them, so linking
# never fails because one product is missing.
LINK_KINDS: dict[str, dict[str, list[str]]] = {
    "bank": {"products": ["transactions"], "optional_products": ["liabilities", "investments"]},
    "investments": {"products": ["investments"], "optional_products": ["transactions"]},
    "loan": {"products": ["liabilities"], "optional_products": ["transactions"]},
}


@dataclass
class PlaidClient:
    settings: Settings
    transport: httpx.BaseTransport | None = None  # tests pass a fake transport
    max_attempts: int = 4
    sleep: Any = time.sleep

    def __post_init__(self) -> None:
        self._http = httpx.Client(base_url=self.settings.plaid_base_url, timeout=30.0, transport=self.transport)

    # -- low level -----------------------------------------------------------
    def call(self, path: str, body: dict | None = None) -> dict:
        if not self.settings.plaid_configured:
            raise PlaidError(0, "CONFIG", "NOT_CONFIGURED", "PLAID_CLIENT_ID and PLAID_SECRET aren't set.")
        payload = {"client_id": self.settings.plaid_client_id, "secret": self.settings.plaid_secret, **(body or {})}
        for attempt in range(1, self.max_attempts + 1):
            try:
                r = self._http.post(path, json=payload)
            except httpx.TransportError as e:
                err = PlaidError(0, "NETWORK", "NETWORK_ERROR", f"{type(e).__name__}: {e}")
                err_retry = True
            else:
                if r.status_code == 200:
                    return r.json()
                try:
                    data = r.json()
                except ValueError:
                    data = {}
                err = PlaidError(
                    r.status_code,
                    data.get("error_type", "UNKNOWN"),
                    data.get("error_code", "UNKNOWN"),
                    data.get("error_message", r.text[:200]),
                    data.get("request_id"),
                )
                err_retry = err.retryable
            if not err_retry or attempt == self.max_attempts:
                log.warning("Plaid %s failed: %s (request %s)", path, err, err.request_id)
                raise err
            delay = min(30.0, 2 ** (attempt - 1)) + random.uniform(0, 0.5)
            log.info("Plaid %s: %s, retrying in %.1fs", path, err.error_code, delay)
            self.sleep(delay)
        raise AssertionError("unreachable")

    # -- endpoints -----------------------------------------------------------
    def create_link_token(self, person: str, kind: str | None = None, access_token: str | None = None) -> str:
        body: dict[str, Any] = {
            "client_name": "Household finances",
            "language": "en",
            "country_codes": ["US"],
            "user": {"client_user_id": person},  # 'me' / 'husband': no personal data
        }
        if self.settings.plaid_redirect_uri:
            body["redirect_uri"] = self.settings.plaid_redirect_uri
        if access_token:  # update mode: reconnect an existing login
            body["access_token"] = access_token
        else:
            body.update(LINK_KINDS[kind or "bank"])
            body["transactions"] = {"days_requested": 730}
        return self.call("/link/token/create", body)["link_token"]

    def exchange_public_token(self, public_token: str) -> tuple[str, str]:
        r = self.call("/item/public_token/exchange", {"public_token": public_token})
        return r["access_token"], r["item_id"]

    def get_item(self, access_token: str) -> dict:
        return self.call("/item/get", {"access_token": access_token})["item"]

    def get_institution(self, institution_id: str) -> dict:
        return self.call("/institutions/get_by_id", {"institution_id": institution_id, "country_codes": ["US"]})[
            "institution"
        ]

    def get_accounts(self, access_token: str) -> list[dict]:
        return self.call("/accounts/get", {"access_token": access_token})["accounts"]

    def transactions_sync(self, access_token: str, cursor: str | None, count: int = 500) -> dict:
        body: dict[str, Any] = {"access_token": access_token, "count": count}
        if cursor:
            body["cursor"] = cursor
        return self.call("/transactions/sync", body)

    def investments_holdings(self, access_token: str) -> dict:
        return self.call("/investments/holdings/get", {"access_token": access_token})

    def liabilities(self, access_token: str) -> dict:
        return self.call("/liabilities/get", {"access_token": access_token})["liabilities"]

    def remove_item(self, access_token: str) -> None:
        self.call("/item/remove", {"access_token": access_token})

    def check_keys(self) -> None:
        """A harmless call that only succeeds with valid keys for PLAID_ENV."""
        self.call("/institutions/get", {"count": 1, "offset": 0, "country_codes": ["US"]})

    # -- sandbox helpers (tests and trying things out) -------------------------
    def sandbox_public_token(self, institution_id: str = "ins_109508", products: list[str] | None = None) -> str:
        return self.call(
            "/sandbox/public_token/create",
            {"institution_id": institution_id, "initial_products": products or ["transactions"]},
        )["public_token"]

    def sandbox_reset_login(self, access_token: str) -> None:
        self.call("/sandbox/item/reset_login", {"access_token": access_token})


_client: PlaidClient | None = None


def get_plaid() -> PlaidClient:
    """FastAPI dependency (tests override it)."""
    global _client
    if _client is None or _client.settings is not get_settings():
        _client = PlaidClient(get_settings())
    return _client
