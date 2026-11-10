# Personal-Financies

A private household finance backend for two people. It links accounts through
Plaid, stores the data in SQLite, and serves `static/household-finances.html`
with its data feed at `/api/finances` (format: `feed-spec.md`).

It runs directly on a Synology NAS (no Docker), reachable only over Tailscale.
Setup steps: [`deploy/synology/README.md`](deploy/synology/README.md). Tailscale
handles login (and two-factor, through each person's Google/Apple/etc.
account); the app only lets in the two emails set in `.env`.

> Work in progress. Setup, deployment and account-linking instructions will be
> completed as the build steps land.

## Run locally (development)

Requires Python 3.12+. Dependencies are pinned in `uv.lock`.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env
.venv/bin/finances gen-keys      # paste the two lines into .env
```

In `.env`, set `APP_ENV=development`, your two emails, and
`DEV_USER_EMAIL` to one of them (this skips Tailscale, development only). Then:

```bash
.venv/bin/finances migrate
.venv/bin/uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Open http://127.0.0.1:8000. Run the tests with `.venv/bin/pytest`.

## Backups

`finances backup` copies the database to `BACKUP_DIR` (the newest 30 are kept).
To restore: stop the app, copy a backup over `data/finances.db`, delete any
`data/finances.db-wal` and `data/finances.db-shm` files, and start the app.
Keep `TOKEN_ENCRYPTION_KEY` backed up separately; without it the stored bank
links can't be decrypted and every account must be linked again.
