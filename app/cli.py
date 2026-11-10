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


@app.command()
def backup(keep: int = typer.Option(30, help="How many backups to keep.")) -> None:
    """Copy the database to BACKUP_DIR, keeping the newest backups."""
    from app.backup import backup as run

    typer.echo(f"Backed up to {run(keep)}")


if __name__ == "__main__":
    app()
