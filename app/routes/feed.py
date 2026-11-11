"""The dashboard's data feed, and a small status endpoint for its banners."""

from datetime import timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import feed, sync
from app.auth import User, current_user
from app.db import get_session
from app.models import PlaidItem

router = APIRouter()


@router.get("/api/finances")
def finances(user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return feed.build(session)


@router.get("/api/status")
def status(user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """Not part of the feed: what the dashboard needs for Sync now and warnings."""
    items = session.scalars(select(PlaidItem).order_by(PlaidItem.institution_name)).all()
    run = sync.last_run(session)
    return {
        "csrfToken": user.csrf_token,
        "linked": len(items),
        "needsLogin": [i.institution_name for i in items if i.status == "reauth_required"],
        "errors": [i.institution_name for i in items if i.status == "error"],
        "syncing": sync.is_running(),
        "lastSync": run.finished_at.replace(tzinfo=timezone.utc).isoformat() if run and run.finished_at else None,
    }
