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


def money(x: float | None, cents: bool = True) -> str:
    """-40 -> "-$40.00" (not "$-40.00")."""
    x = float(x or 0)
    s = f"${abs(x):,.2f}" if cents else f"${abs(x):,.0f}"
    return f"-{s}" if x < 0 else s


templates.env.filters["localtime"] = localtime
templates.env.filters["money"] = money
templates.env.filters["shortdate"] = lambda d: d.strftime("%b %-d, %Y") if d else ""
