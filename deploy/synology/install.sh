#!/bin/bash
# One-time install. Run as the finances user after cloning the repository:
#   sudo -u finances /volume1/finances/app/deploy/synology/install.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_user
cd "$BASE"
mkdir -p tools/bin data backups logs run

# 1. uv (a single static binary), pinned and checksum-verified.
if [ ! -x "$UV" ] || ! "$UV" --version | grep -q "$UV_VERSION"; then
  echo "Installing uv $UV_VERSION..."
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$UV_TARGET.tar.gz"
  echo "$UV_SHA256  $tmp/uv.tar.gz" | sha256sum -c - >/dev/null || { echo "uv download failed its checksum check." >&2; exit 1; }
  tar -xzf "$tmp/uv.tar.gz" -C "$tmp"
  mv "$tmp/uv-$UV_TARGET/uv" "$UV"
  rm -rf "$tmp"
fi

# 2. Python 3.12 and the app's exact locked dependencies.
echo "Installing Python $PYTHON_VERSION and dependencies (a few minutes the first time)..."
"$UV" python install "$PYTHON_VERSION"
(cd "$APP" && "$UV" sync --frozen --no-dev --python "$PYTHON_VERSION")

# 3. Settings file.
if [ ! -f "$BASE/.env" ]; then
  echo
  read -r -p "Your email (the one you sign in to Tailscale with): " me
  read -r -p "Your husband's email (his Tailscale sign-in): " him
  {
    echo "APP_ENV=production"
    echo "ME_EMAIL=$me"
    echo "HUSBAND_EMAIL=$him"
    "$BASE/venv/bin/finances" gen-keys 2>/dev/null
    echo "DATABASE_URL=sqlite:///$BASE/data/finances.db"
    echo "BACKUP_DIR=$BASE/backups"
    echo "# Plaid keys (dashboard.plaid.com -> Developers -> Keys):"
    echo "PLAID_ENV=sandbox"
    echo "PLAID_CLIENT_ID="
    echo "PLAID_SECRET="
    echo "# PLAID_REDIRECT_URI=https://YOUR-NAS.YOUR-TAILNET.ts.net/link/oauth"
  } > "$BASE/.env"
  chmod 600 "$BASE/.env"
  echo "Created $BASE/.env"
  echo "IMPORTANT: save the TOKEN_ENCRYPTION_KEY line from that file in your password manager."
fi

# 4. Database.
(cd "$BASE" && "$BASE/venv/bin/finances" migrate)

echo
echo "Installed. Next: create the Task Scheduler tasks (see deploy/synology/README.md)."
