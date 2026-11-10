"""SQLite backups: a consistent copy taken while the app keeps running.

Restore (see README): stop the app, copy a backup over the database file,
delete any leftover finances.db-wal / finances.db-shm files, start the app.
"""

import sqlite3
from datetime import datetime
from pathlib import Path

from app.config import get_settings


def db_path() -> Path:
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        raise RuntimeError("Backups here are for SQLite; use your database's own tools otherwise.")
    return Path(url.removeprefix("sqlite:///"))


def backup(keep: int = 30) -> Path:
    src = db_path()
    if not src.exists():
        raise FileNotFoundError(f"No database at {src}")
    out_dir = Path(get_settings().backup_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"finances-{datetime.now():%Y%m%d-%H%M%S}.db"
    with sqlite3.connect(src) as s, sqlite3.connect(dest) as d:
        s.backup(d)  # SQLite's online backup API: safe while the app writes
    with sqlite3.connect(dest) as d:
        if d.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            dest.unlink()
            raise RuntimeError("Backup failed its integrity check and was removed.")
    for old in sorted(out_dir.glob("finances-*.db"))[:-keep]:
        old.unlink()
    return dest
