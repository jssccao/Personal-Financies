"""Jinja templates shared by the pages (autoescaping on)."""

from datetime import datetime, timezone
from pathlib import Path

from fastapi.templating import Jinja2Templates

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def localtime(d: datetime | None) -> str:
    """Stored times are UTC; show them in the server's (NAS's) local time."""
    if d is None:
        return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone().strftime("%b %-d, %-I:%M %p")


templates.env.filters["localtime"] = localtime
