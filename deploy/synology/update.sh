#!/bin/bash
# Pulls the latest code for the checked-out branch and restarts the app:
#   sudo -u finances /volume1/finances/app/deploy/synology/update.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_user
GIT="$(find_git)"
cd "$APP"
branch="$("$GIT" rev-parse --abbrev-ref HEAD)"
"$GIT" fetch --quiet origin "$branch"
before="$("$GIT" rev-parse --short HEAD)"
"$GIT" reset --quiet --hard "origin/$branch"
echo "Updated $branch: $before -> $("$GIT" rev-parse --short HEAD)"

"$UV" sync --frozen --no-dev --python "$PYTHON_VERSION" --quiet
(cd "$BASE" && "$BASE/venv/bin/finances" migrate)

# Restart the supervisor too, so changes to these scripts take effect.
"$SCRIPT_DIR/stop.sh" >/dev/null
for _ in $(seq 1 20); do
  [ -f "$BASE/run/supervisor.pid" ] || break
  sleep 0.5
done
"$SCRIPT_DIR/run.sh"
