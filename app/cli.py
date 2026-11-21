"""Command-line tools:  finances --help"""

import secrets

import typer

app = typer.Typer(help="Household finances maintenance commands.", no_args_is_help=True)


def _alembic_config():  # noqa: ANN202
    from pathlib import Path

    from alembic.config import Config

    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    return cfg


@app.command()
def migrate() -> None:
    """Create or upgrade the database to the latest schema."""
    from alembic import command

    command.upgrade(_alembic_config(), "head")
    typer.echo("Database is up to date.")


@app.command("gen-keys")
def gen_keys() -> None:
    """Print new values for SECRET_KEY and TOKEN_ENCRYPTION_KEY to put in .env."""
    from app.crypto import new_key

    typer.echo(f"SECRET_KEY={secrets.token_urlsafe(48)}")
    typer.echo(f"TOKEN_ENCRYPTION_KEY={new_key()}")
    typer.echo("# Keep a copy of TOKEN_ENCRYPTION_KEY somewhere safe, apart from the database backups.", err=True)


@app.command("plaid-check")
def plaid_check() -> None:
    """Check that the Plaid keys in .env work, without showing them."""
    from app.config import get_settings
    from app.plaid_client import PlaidClient, PlaidError

    s = get_settings()
    cid, sec = s.plaid_client_id or "", s.plaid_secret or ""
    typer.echo(f"PLAID_ENV:       {s.plaid_env}")
    typer.echo(f"PLAID_CLIENT_ID: {'missing' if not cid else f'{len(cid)} characters (expected 24)'}")
    typer.echo(f"PLAID_SECRET:    {'missing' if not sec else f'{len(sec)} characters (expected 30)'}")
    for label, v in (("PLAID_CLIENT_ID", cid), ("PLAID_SECRET", sec)):
        if v and not all(c in "0123456789abcdef" for c in v):
            typer.echo(f"  {label} has characters other than 0-9 and a-f: check for typos or placeholder text.")
    try:
        PlaidClient(s, max_attempts=1).check_keys()
    except PlaidError as e:
        typer.echo(f"Plaid says: {e.error_code}")
        if e.error_code == "INVALID_API_KEYS":
            typer.echo(f"The client_id and secret don't match for {s.plaid_env}. Use the {s.plaid_env.capitalize()} secret.")
        raise typer.Exit(1)
    typer.echo(f"OK: Plaid accepted the keys for {s.plaid_env}.")

    uri = s.plaid_redirect_uri
    typer.echo(f"PLAID_REDIRECT_URI: {uri or 'not set (only needed for banks that log in on their own site)'}")
    if uri:
        if not uri.startswith("https://") or not uri.endswith("/link/oauth"):
            typer.echo("  It should start with https:// and end with /link/oauth.")
        try:
            PlaidClient(s, max_attempts=1).create_link_token("me", kind="bank")
        except PlaidError as e:
            typer.echo(f"Plaid says: {e.error_code}: {e.message}")
            if e.error_code == "INVALID_FIELD":
                typer.echo("Add exactly this address in the Plaid dashboard under Developers -> API -> Allowed redirect URIs:")
                typer.echo(f"  {uri}")
            raise typer.Exit(1)
        typer.echo("OK: Plaid accepted the redirect address.")


def _session():  # noqa: ANN202
    from app.db import _sessionmaker

    return _sessionmaker()()


@app.command()
def sync() -> None:
    """Sync all linked logins now and re-run the cleaning rules."""
    from app.plaid_client import get_plaid
    from app.sync import SyncBusy, run_sync

    with _session() as s:
        try:
            run = run_sync(s, get_plaid(), "cli")
        except SyncBusy as e:
            typer.echo(str(e))
            raise typer.Exit(1) from None
        typer.echo(run.summary)
        if not run.ok:
            raise typer.Exit(1)


@app.command()
def uncategorized(
    limit: int = typer.Option(40, help="How many merchants to list."),
    since: str = typer.Option("3y", help="ytd, 30d, 3m, 12m or 3y (default)."),
) -> None:
    """List merchants that are counted as spending but have no category."""
    from datetime import date

    from app.cleaning import uncategorized_merchants
    from app.routes.manage import UNC_RANGES, unc_since

    if since not in UNC_RANGES:
        typer.echo(f"--since must be one of: {', '.join(UNC_RANGES)}")
        raise typer.Exit(1)
    with _session() as s:
        rows = uncategorized_merchants(s, since=unc_since(since, date.today()))
    if not rows:
        typer.echo("Everything is categorized.")
        return
    typer.echo(f"{'Merchant':36} {'Count':>5} {'Total':>11}  Account / Plaid category")
    for r in rows[:limit]:
        typer.echo(f"{r['merchant'][:36]:36} {r['count']:>5} {r['total']:>11,.2f}  {r['account']} / {r['plaid']}")
        where = "; ".join(f"{name} ({owner})" for name, owner in r["accounts"].items())
        typer.echo(f"    {where} · {r['first']} to {r['last']}")
    typer.echo("\nAssign one with:  finances add-rule \"MERCHANT\" CATEGORY")


@app.command()
def summary() -> None:
    """What's stored: transactions per login, spending by category for the
    last two months, and what was left out of spending and why."""
    from collections import Counter, defaultdict
    from datetime import date

    from sqlalchemy import select

    from app.models import Account, PlaidItem, SyncRun, Transaction

    with _session() as s:
        last = s.scalar(select(SyncRun).order_by(SyncRun.id.desc()).limit(1))
        typer.echo(f"Last sync: {last.started_at:%Y-%m-%d %H:%M} UTC, {last.summary}" if last else "Never synced.")
        for item in s.scalars(select(PlaidItem).order_by(PlaidItem.id)):
            n = s.query(Transaction).join(Account).filter(Account.item_id == item.id).count()
            typer.echo(f"  {item.institution_name}: {len(item.accounts)} accounts, {n} transactions, status {item.status}")
        from app.investments import allocation

        accts = s.scalars(select(Account).where(Account.hidden.is_(False)).order_by(Account.type, Account.name)).all()
        inv = [a for a in accts if a.type in ("investment", "brokerage")]
        if inv:
            typer.echo("\nInvestments:")
            for a in inv:
                mix = allocation(a)
                mix_s = ", ".join(f"{k} {'<1%' if v < 0.005 else f'{v:.0%}'}" for k, v in mix.items()) if mix else "no holdings reported"
                typer.echo(f"  {a.name[:30]:30} {a.current_balance or 0:>14,.2f}  {len(a.holdings)} holdings: {mix_s}")
        debts = [a for a in accts if a.type in ("credit", "loan")]
        if debts:
            typer.echo("\nCards and loans:")
            for a in debts:
                bits = []
                if a.rate is not None:
                    bits.append(f"{a.rate:g}%")
                if a.payment:
                    bits.append(f"{'min ' if a.type == 'credit' else ''}{a.payment:,.2f}/mo")
                if a.original_balance:
                    bits.append(f"originally {a.original_balance:,.0f}")
                if a.next_payment_due:
                    bits.append(f"due {a.next_payment_due}")
                typer.echo(f"  {a.name[:30]:30} {-(a.current_balance or 0):>14,.2f}  {', '.join(bits) or 'no details from Plaid'}")

        txns = s.scalars(select(Transaction).join(Account).where(Account.hidden.is_(False))).all()
        if not txns:
            typer.echo("No transactions stored yet. Try Sync now in a minute; Plaid may still be preparing them.")
            return
        first, last_d = min(t.date for t in txns), max(t.date for t in txns)
        typer.echo(f"{len(txns)} transactions from {first} to {last_d}.")

        today = date.today()
        months = []
        y, m = today.year, today.month
        for _ in range(2):
            m -= 1
            if m == 0:
                y, m = y - 1, 12
            months.append((y, m))
        by = defaultdict(lambda: defaultdict(float))
        for t in txns:
            if not t.excluded and not t.pending and (t.date.year, t.date.month) in months:
                by[t.category][(t.date.year, t.date.month)] += t.amount
        hdr = "".join(f"{date(y, m, 1):%b %Y}".rjust(12) for y, m in reversed(months))
        typer.echo(f"\nSpending by category{hdr}")
        for cat in sorted(by, key=lambda c: -sum(by[c].values())):
            typer.echo(f"  {cat:24}" + "".join(f"{by[cat].get(k, 0):>12,.2f}" for k in reversed(months)))
        totals = "".join(f"{sum(by[c].get(k, 0) for c in by):>12,.2f}" for k in reversed(months))
        typer.echo(f"  {'Total':24}{totals}")

        reasons = Counter(t.exclude_reason for t in txns if t.excluded)
        typer.echo("\nLeft out of spending (all dates):")
        for r, n in reasons.most_common():
            typer.echo(f"  {r:26}{n:>6}")
        pend = sum(1 for t in txns if t.pending)
        if pend:
            typer.echo(f"  {'pending (shown once posted)':26}{pend:>6}")


@app.command()
def holdings() -> None:
    """Every investment holding and how it was classified (Stocks/Bonds/Cash/Other)."""
    import json

    from sqlalchemy import select

    from app.models import Account, Holding

    with _session() as s:
        rows = s.scalars(select(Holding).join(Account).order_by(Account.name, Holding.value.desc())).all()
        if not rows:
            typer.echo("No holdings stored. Run a sync first.")
            return
        current = None
        for h in rows:
            if h.account.name != current:
                current = h.account.name
                typer.echo(f"\n{current}")
            classes = ", ".join(f"{k} {v:.0%}" for k, v in json.loads(h.asset_classes).items())
            typer.echo(f"  {h.name[:40]:40} {(h.security_type or '-')[:14]:14} {h.value:>12,.2f}  {classes}")
    typer.echo("\nIf a fund is classified wrongly, tell whoever maintains this app; the rules are in app/investments.py.")


@app.command()
def categories() -> None:
    """List the categories."""
    from sqlalchemy import select

    from app.models import Category

    with _session() as s:
        for c in sorted(s.scalars(select(Category)), key=lambda c: c.name.casefold()):
            typer.echo(c.name)
    typer.echo("Exclude   (special: leaves matching transactions out of spending)")


@app.command()
def rules() -> None:
    """List the category rules, highest priority first."""
    from sqlalchemy import select

    from app.models import CategoryRule

    with _session() as s:
        rows = s.scalars(select(CategoryRule).order_by(CategoryRule.priority.desc(), CategoryRule.pattern)).all()
    typer.echo(f"{'ID':>4} {'Pri':>4}  {'Pattern':36} Category")
    for r in rows:
        typer.echo(f"{r.id:>4} {r.priority:>4}  {r.pattern[:36]:36} {r.category}" + (f"  ({r.note})" if r.note else ""))


@app.command("add-rule")
def add_rule(
    pattern: str = typer.Argument(..., help="Text to look for in the merchant name (case doesn't matter). Prefix re: for a regex."),
    category: str = typer.Argument(..., help="A category name, or Exclude."),
    priority: int = typer.Option(60, help="Higher wins when several rules match."),
    note: str = typer.Option(None, help="Optional note."),
) -> None:
    """Add a rule (and the category, if new), then re-run the cleaning."""
    from app.cleaning import EXCLUDE, reclassify
    from app.models import Category, CategoryRule

    with _session() as s:
        if category != EXCLUDE and s.get(Category, category) is None:
            existing = {c.name.lower(): c.name for c in s.query(Category)}
            if category.lower() in existing:
                category = existing[category.lower()]
            else:
                s.add(Category(name=category, sort=100))
                typer.echo(f"New category: {category}")
        s.add(CategoryRule(pattern=pattern.strip().lower() if not pattern.startswith("re:") else pattern.strip(),
                           category=category, priority=priority, note=note))
        s.flush()
        changed = reclassify(s)
        s.commit()
    typer.echo(f"Rule added: '{pattern}' -> {category}. {changed} transaction(s) updated.")


@app.command("delete-rule")
def delete_rule(rule_id: int) -> None:
    """Delete a rule by its ID (see `finances rules`)."""
    from app.cleaning import reclassify
    from app.models import CategoryRule

    with _session() as s:
        r = s.get(CategoryRule, rule_id)
        if r is None:
            typer.echo("No rule with that ID.")
            raise typer.Exit(1)
        s.delete(r)
        s.flush()
        changed = reclassify(s)
        s.commit()
    typer.echo(f"Deleted. {changed} transaction(s) updated.")


@app.command()
def reclassify() -> None:
    """Re-run the cleaning rules on every transaction."""
    from app.cleaning import reclassify as run

    with _session() as s:
        changed = run(s)
        s.commit()
    typer.echo(f"{changed} transaction(s) updated.")


@app.command("reset-plaid-data")
def reset_plaid_data(yes: bool = typer.Option(False, "--yes", help="Confirm deleting the data.")) -> None:
    """Delete every linked login with its accounts, transactions and holdings
    (e.g. before moving from sandbox to production). Category rules,
    categories and settings are kept. Logins are also removed at Plaid when
    possible. Make a backup first."""
    from sqlalchemy import delete, select

    from app import linking
    from app.models import PlaidItem, SyncRun
    from app.plaid_client import PlaidError, get_plaid

    with _session() as s:
        items = s.scalars(select(PlaidItem)).all()
        if not yes:
            typer.echo(f"This deletes {len(items)} linked login(s) and all their accounts, transactions and holdings.")
            typer.echo("Rules, categories and settings are kept. Run `finances backup` first, then add --yes.")
            raise typer.Exit(1)
        for item in items:
            try:
                get_plaid().remove_item(linking.access_token(item))
            except (PlaidError, ValueError):
                pass  # e.g. a sandbox login after switching to production: nothing to remove there
            s.delete(item)
        s.execute(delete(SyncRun))
        s.commit()
    typer.echo(f"Deleted {len(items)} linked login(s). Restart the app, then link your accounts again.")


@app.command("sandbox-break-login")
def sandbox_break_login() -> None:
    """Sandbox only: make every linked login need a new bank login, to try Reconnect."""
    from sqlalchemy import select

    from app import linking
    from app.config import get_settings
    from app.models import PlaidItem
    from app.plaid_client import get_plaid

    if get_settings().plaid_env != "sandbox":
        typer.echo("Only available in sandbox.")
        raise typer.Exit(1)
    with _session() as s:
        for item in s.scalars(select(PlaidItem)):
            get_plaid().sandbox_reset_login(linking.access_token(item))
            typer.echo(f"{item.institution_name}: now needs a new login (shows after the next sync).")


@app.command()
def backup(keep: int = typer.Option(30, help="How many backups to keep.")) -> None:
    """Copy the database to BACKUP_DIR, keeping the newest backups."""
    from app.backup import backup as run

    typer.echo(f"Backed up to {run(keep)}")


if __name__ == "__main__":
    app()
