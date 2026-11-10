#!/bin/bash
# Shows whether the app is running and answering.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
if [ -f "$BASE/run/app.pid" ] && kill -0 "$(cat "$BASE/run/app.pid")" 2>/dev/null; then
  echo "App process: running (pid $(cat "$BASE/run/app.pid"))"
else
  echo "App process: not running"
fi
if curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
  echo "Health check: OK"
else
  echo "Health check: no answer on 127.0.0.1:$PORT"
fi
echo "Last log lines:"
tail -n 5 "$BASE/logs/app.log" 2>/dev/null || echo "(no log yet)"
