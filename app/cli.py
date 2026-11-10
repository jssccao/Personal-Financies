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


@app.command()
def backup(keep: int = typer.Option(30, help="How many backups to keep.")) -> None:
    """Copy the database to BACKUP_DIR, keeping the newest backups."""
    from app.backup import backup as run

    typer.echo(f"Backed up to {run(keep)}")


if __name__ == "__main__":
    app()
