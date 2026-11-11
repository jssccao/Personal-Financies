"""FastAPI application: security headers, login, the dashboard page."""

import secrets
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from app import redact
from app.auth import AuthError, User, current_user
from app.config import get_settings
from app.routes import accounts
from app.routes import feed as feed_routes
from app.routes import manage
from app.routes import sync as sync_routes
from app.templating import templates

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = ROOT / "static" / "household-finances.html"


def create_app() -> FastAPI:
    settings = get_settings()
    redact.install()
    @asynccontextmanager
    async def lifespan(_app: FastAPI):  # noqa: ANN202
        stop = None
        if settings.sync_schedule:
            from app.sync import start_scheduler

            stop = start_scheduler()
        yield
        if stop:
            stop.set()

    app = FastAPI(
        lifespan=lifespan,
        title="Household finances",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # noqa: ANN001, ANN202
        request.state.nonce = secrets.token_urlsafe(16)
        response: Response = await call_next(request)
        nonce = request.state.nonce
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}' https://cdn.plaid.com; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com; "
            "img-src 'self' data:; "
            "connect-src 'self' https://*.plaid.com; "
            "frame-src https://*.plaid.com; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.exception_handler(AuthError)
    async def auth_error(request: Request, exc: AuthError):  # noqa: ANN202
        if request.url.path.startswith("/api/") or "text/html" not in request.headers.get("accept", ""):
            return JSONResponse({"error": exc.message}, status_code=exc.status)
        return templates.TemplateResponse(
            request, "denied.html", {"message": exc.message, "nonce": request.state.nonce}, status_code=exc.status
        )

    app.include_router(accounts.router)
    app.include_router(sync_routes.router)
    app.include_router(feed_routes.router)
    app.include_router(manage.router)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict:
        # No login, and no data: used by status.sh.
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request, user: User = Depends(current_user)) -> HTMLResponse:
        return HTMLResponse(_dashboard_html().replace("<script>", f'<script nonce="{request.state.nonce}">', 1))

    @app.get("/household-finances.html", include_in_schema=False)
    def dashboard_alias() -> RedirectResponse:
        return RedirectResponse("/", status_code=308)

    @app.get("/api/me")
    def me(user: User = Depends(current_user)) -> dict:
        return {"email": user.email, "person": user.person, "name": user.name}

    return app


@lru_cache
def _dashboard_html() -> str:
    return DASHBOARD.read_text(encoding="utf-8")
