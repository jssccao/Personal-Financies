#!/bin/bash
# Shared settings for the Synology scripts. Sourced, not run.
#
# Layout (BASE is the shared folder, normally /volume1/finances):
#   BASE/app       this repository (git checkout)
#   BASE/venv      Python environment
#   BASE/tools     uv, Python 3.12 and caches
#   BASE/data      the SQLite database
#   BASE/backups   nightly database copies (back these up off the NAS)
#   BASE/logs      app logs
#   BASE/run       process id files
#   BASE/.ssh      the GitHub deploy key
#   BASE/.env      settings and secrets (readable only by the finances user)

set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$(cd "$SCRIPT_DIR/../.." && pwd)"
BASE="$(cd "$APP/.." && pwd)"

UV_VERSION="0.13.5"
case "$(uname -m)" in
  aarch64) UV_TARGET="aarch64-unknown-linux-musl"; UV_SHA256="7906c79adb21c81abd559841ba76bb1d9af9d791acac7a041b2972e03ae16538" ;;
  x86_64)  UV_TARGET="x86_64-unknown-linux-musl";  UV_SHA256="57ef9d9ccb01fb1bd998df995b0dd221b52f7d7841fbea93f2d4463bf61fb7a9" ;;
  *) echo "Unsupported processor: $(uname -m)" >&2; exit 1 ;;
esac
PYTHON_VERSION="3.12"
PORT="${PORT:-8471}"

export UV_INSTALL_DIR="$BASE/tools/bin"
export UV_PYTHON_INSTALL_DIR="$BASE/tools/python"
export UV_CACHE_DIR="$BASE/tools/cache"
export UV_PROJECT_ENVIRONMENT="$BASE/venv"
export UV_PYTHON_PREFERENCE="only-managed"   # never use DSM's own Python 3.8
export HOME="$BASE"  # DSM users may have no home folder
UV="$UV_INSTALL_DIR/uv"

export GIT_SSH_COMMAND="ssh -i $BASE/.ssh/deploy_key -o IdentitiesOnly=yes -o UserKnownHostsFile=$BASE/.ssh/known_hosts -o StrictHostKeyChecking=accept-new"

find_git() {
  for g in git /usr/bin/git /usr/local/bin/git /var/packages/Git/target/bin/git; do
    if command -v "$g" >/dev/null 2>&1; then echo "$g"; return 0; fi
  done
  echo "git not found. Install the Git Server package from Package Center." >&2
  return 1
}

require_user() {
  if [ "$(id -un)" != "finances" ]; then
    echo "Run this as the finances user:  sudo -u finances $0" >&2
    exit 1
  fi
}
