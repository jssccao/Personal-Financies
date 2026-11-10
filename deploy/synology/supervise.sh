#!/bin/bash
# Keeps the app running: restarts it if it exits. Started by run.sh.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$BASE"
log="$BASE/logs/app.log"

trap 'kill "$(cat "$BASE/run/app.pid" 2>/dev/null)" 2>/dev/null; rm -f "$BASE/run/app.pid" "$BASE/run/supervisor.pid"; exit 0' TERM INT

while true; do
  # Keep the log from growing without limit: one 10 MB old copy.
  if [ -f "$log" ] && [ "$(stat -c %s "$log")" -gt 10485760 ]; then mv -f "$log" "$log.1"; fi

  echo "$(date '+%F %T') starting app" >>"$log"
  "$BASE/venv/bin/finances" migrate >>"$log" 2>&1 || true
  # 127.0.0.1 only: Tailscale Serve is the only way in. --no-proxy-headers keeps
  # the login check seeing the real (loopback) client address.
  "$BASE/venv/bin/uvicorn" --factory app.main:create_app \
    --host 127.0.0.1 --port "$PORT" --no-proxy-headers --workers 1 >>"$log" 2>&1 &
  echo $! > "$BASE/run/app.pid"
  wait $! || true
  echo "$(date '+%F %T') app exited; restarting in 5 seconds" >>"$log"
  sleep 5
done
