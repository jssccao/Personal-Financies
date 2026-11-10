"""Login and CSRF protection.

Login is handled by Tailscale. Tailscale Serve proxies HTTPS requests from the
tailnet to this app on 127.0.0.1 and adds a `Tailscale-User-Login` header with
the signed-in user's email. The app listens only on 127.0.0.1 inside the
Tailscale container's network, so nothing but Serve can reach it to set the
header. We also check that the request came from 127.0.0.1, so a misconfigured
bind address fails closed. (Run uvicorn with --no-proxy-headers so that
X-Forwarded-For can't change the client address this check sees.)

Two-factor authentication comes from each person's identity provider (Google,
Apple, ...) used to sign in to Tailscale. There is no password handling here.
"""

import hashlib
import hmac
from dataclasses import dataclass

from fastapi import Depends, Request

from app.config import Settings, get_settings

IDENTITY_HEADER = "Tailscale-User-Login"
NAME_HEADER = "Tailscale-User-Name"
CSRF_HEADER = "X-CSRF-Token"
CSRF_FIELD = "csrf_token"
LOOPBACK = {"127.0.0.1", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class AuthError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message


@dataclass(frozen=True)
class User:
    email: str
    person: str  # 'me' or 'husband'
    name: str
    csrf_token: str


def csrf_token_for(email: str, settings: Settings) -> str:
    return hmac.new(settings.secret_key.encode(), f"csrf:{email}".encode(), hashlib.sha256).hexdigest()


def _identity(request: Request, settings: Settings) -> tuple[str, str] | None:
    email = request.headers.get(IDENTITY_HEADER)
    host = request.client.host if request.client else None
    if email and host in LOOPBACK:
        return email.strip().lower(), request.headers.get(NAME_HEADER, "")
    if settings.dev_user_email:  # only possible with APP_ENV=development (checked in config)
        return settings.dev_user_email, "Developer"
    return None


def current_user(request: Request, settings: Settings = Depends(get_settings)) -> User:
    ident = _identity(request, settings)
    if ident is None:
        raise AuthError(401, "Open this site through Tailscale while signed in to your tailnet.")
    email, name = ident
    person = settings.person_for(email)
    if person is None:
        raise AuthError(403, "This account isn't allowed to use this site.")
    return User(email=email, person=person, name=name or email, csrf_token=csrf_token_for(email, settings))


async def require_csrf(request: Request, user: User = Depends(current_user)) -> User:
    """Use on every route that changes something (POST/PUT/PATCH/DELETE)."""
    if request.method in SAFE_METHODS:
        return user
    # Browsers send Sec-Fetch-Site; refuse anything that came from another site.
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None and site not in ("same-origin", "none"):
        raise AuthError(403, "Cross-site request refused.")
    sent = request.headers.get(CSRF_HEADER)
    if sent is None and request.headers.get("content-type", "").startswith(
        ("application/x-www-form-urlencoded", "multipart/form-data")
    ):
        sent = (await request.form()).get(CSRF_FIELD)
    if not isinstance(sent, str) or not hmac.compare_digest(sent, user.csrf_token):
        raise AuthError(403, "Missing or invalid CSRF token. Reload the page and try again.")
    return user
