# Personal-Financies

A private household finance site for two people. It links bank, card,
investment and loan logins through Plaid (read-only), syncs them daily into
SQLite, cleans the data (no double counting) and serves the dashboard
`static/household-finances.html` with its feed at `/api/finances`, in the
format of `feed-spec.md`.

It runs on a Synology NAS without Docker, and only your Tailscale network can
reach it. Tailscale handles sign-in, with two-factor through each person's
Google, Apple or other account. The app lets in only the two emails in `.env`.

- **Set up on the NAS:** [`deploy/synology/README.md`](deploy/synology/README.md)
- **Moving from sandbox to real accounts:** [`docs/production-checklist.md`](docs/production-checklist.md)

## Pages

| Page | What it's for |
|---|---|
| `/` | The dashboard: last 30 days by default, or any month from the period picker; spending by month; tap a category to see its merchants and largest transactions; searchable transactions. **Sync now**, plus warnings when a bank needs you to log in again. |
| `/accounts` | Link, reconnect and remove bank logins. Set each account's owner (me, husband, joint), hide accounts. |
| `/categories` | Merchants that need a category, change any merchant's category, manage rules. |
| `/settings` | Monthly incomes, home value, mortgage details Plaid doesn't report. |

## How the data is cleaned

- **Signs:** spending is positive. Refunds and credits are negative.
- **Left out of spending:**
  - credit card payments
  - transfers between your own accounts (matched by amount within 4 days)
  - investment contributions
  - income and deposits
  - pending transactions
  - activity inside investment, loan and savings/CD accounts
- **Mortgage:** a payment from checking counts once, as Housing.
- **Categories:** from editable rules first (merchant pattern → category,
  highest priority wins), then Plaid's own category, else "Uncategorized".
  The starting rules include PayRange → Household, Costco → Groceries,
  Allstate → Insurance, Tesla Supercharger and ChargePoint → Transport,
  Paze credits and annual fee refunds → Credits.
- **Merchant names:** processor prefixes (`TST*`, `SQ *`, `DD *`, `PAYPAL *`,
  ...) and trailing store numbers are removed.
- **Investments:** each holding is split into Stocks / Bonds / Cash / Other by
  its type and name, and each account's allocation is value-weighted. Funds
  are classified by name, so it's an estimate. `finances holdings` shows each
  one.

The full order of decisions is at the top of `app/cleaning.py`.

## Adding or removing a linked account

**Add:**
1. Open **Accounts** and choose **Bank or credit card**, **Investment or
   retirement** or **Mortgage or loan**.
2. Log in to the bank in Plaid's window. Each of you links your own logins
   while signed in to Tailscale as yourself. The accounts are marked as
   belonging to whoever linked them.
3. Change any account to **Joint** with its owner menu.
4. If both of you link the same joint account, the second copy is hidden
   automatically so nothing is counted twice. You can unhide it on the
   Accounts page.

**Reconnect:** when a bank needs a new login, the dashboard and the Accounts
page show a warning. Click **Reconnect** and log in. Nothing is lost.

**Remove:** on **Accounts**, click **Remove** on the login. This cancels
Plaid's access at the bank and deletes its accounts and transactions here.
To keep an account without counting it, tick **Hide** instead. That also
leaves out the payments and transfers to it from your other accounts.

## Running locally (development)

Requires Python 3.12 or newer. Dependencies are pinned in `uv.lock`.

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -e ".[dev]"
```

```bash
cp .env.example .env
```

```bash
.venv/bin/finances gen-keys
```

Paste the two lines that `gen-keys` prints into `.env`. Then set
`APP_ENV=development`, your two emails, `DEV_USER_EMAIL` to one of them (this
skips Tailscale, in development only) and your Plaid **sandbox** keys. Then:

```bash
.venv/bin/finances migrate
```

```bash
.venv/bin/uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Open http://127.0.0.1:8000. In sandbox, log in to any bank with `user_good` /
`pass_good`.

Run the tests (no Plaid keys needed, they use a fake Plaid):

```bash
.venv/bin/pytest
```

## Command line

Run `finances --help` for the full list. On the NAS, use
`sudo -u finances /volume1/finances/app/deploy/synology/finances.sh <command>`.

| Command | What it does |
|---|---|
| `sync` | Sync all logins now |
| `summary` | Stored transactions, spending by category, investments, loans, what was left out and why |
| `uncategorized` | Merchants without a category |
| `add-rule "pattern" Category` | Add a rule (`Exclude` leaves matches out of spending) |
| `rules`, `delete-rule ID`, `categories`, `reclassify` | Manage rules |
| `holdings` | Each investment holding and its asset class |
| `plaid-check` | Check the Plaid keys and redirect address without showing them |
| `backup` | Copy the database to `BACKUP_DIR`, keeping 30 |
| `reset-plaid-data --yes` | Delete all linked logins and their data (keeps rules and settings) |
| `migrate`, `gen-keys` | Set up the database, make new secret keys |

## Backups and restore

The NAS backs up the database nightly (`finances backup` from Task
Scheduler), and Hyper Backup copies those files off the NAS. To restore:

1. Stop the app.
2. Copy a backup over `data/finances.db`.
3. Delete `data/finances.db-wal` and `data/finances.db-shm`.
4. Start the app.

Steps are in the NAS guide.

Keep `TOKEN_ENCRYPTION_KEY` in your password manager. Without it, a restored
database can't use its bank links and every account must be linked again.

## Security

- **Access tokens:** Plaid access tokens are exchanged and used on the server
  only, encrypted at rest (Fernet), and never sent to the browser.
- **Secrets:** they live in `.env` on the NAS, which only the app's own user
  can read. Logs and error messages have tokens, secrets and long account
  numbers removed.
- **Sign-in:** every page except `/healthz` requires the Tailscale sign-in of
  one of the two allowed emails. The app listens on 127.0.0.1 only, and
  Tailscale Serve is the only way in.
- **Web protections:** HTTPS, secure headers (with a strict Content Security
  Policy), and CSRF protection on every change.
- **Read-only:** no payments, transfers or trading.

## Layout

```
app/            FastAPI app
  auth.py         Tailscale sign-in check, CSRF
  plaid_client.py Plaid REST calls, retries with backoff, redacted errors
  linking.py      link / reconnect / remove logins
  sync.py         daily and manual sync (transactions, holdings, liabilities)
  cleaning.py     merchant names, categories, what counts as spending
  investments.py  asset classes, allocation, liabilities
  feed.py         /api/finances
  routes/, templates/  pages and API
migrations/     Alembic database migrations
static/         the dashboard
deploy/synology/ NAS install, run, update, backup scripts and guide
tests/          pytest, with a fake Plaid
```
