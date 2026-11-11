"""Sync now, and sync status."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import sync
from app.auth import User, current_user, require_csrf
from app.db import get_session

router = APIRouter()


def _status(session: Session) -> dict:
    run = sync.last_run(session)
    return {
        "running": sync.is_running() or (run is not None and run.finished_at is None and _recent(run.started_at)),
        "last": None
        if run is None
        else {
            "started_at": _iso(run.started_at),
            "finished_at": _iso(run.finished_at),
            "ok": run.ok,
            "summary": run.summary,
            "trigger": run.trigger,
        },
    }


def _iso(d: datetime | None) -> str | None:
    return d.replace(tzinfo=timezone.utc).isoformat() if d else None


def _recent(d: datetime) -> bool:
    return (datetime.now(timezone.utc) - d.replace(tzinfo=timezone.utc)).total_seconds() < 1800


@router.get("/api/sync")
def sync_status(user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return _status(session)


@router.post("/api/sync")
def sync_now(user: User = Depends(require_csrf), session: Session = Depends(get_session)) -> dict:
    st = _status(session)
    if st["running"]:
        return {"started": False, "message": "A sync is already running.", **st}
    last = st["last"]
    if last and last["finished_at"]:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(last["finished_at"])).total_seconds()
        if age < sync.MIN_SECONDS_BETWEEN_MANUAL:
            return {"started": False, "message": "Synced less than a minute ago.", **st}
    started = sync.start_background("manual")
    return {"started": started, "message": "Sync started." if started else "A sync is already running."}
