#!/bin/bash
# Runs a `finances` command with the app's settings, e.g.:
#   sudo -u finances /volume1/finances/app/deploy/synology/finances.sh uncategorized
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_user
cd "$BASE"
exec "$BASE/venv/bin/finances" "$@"
