#!/bin/bash
# Starts the app in the background and returns. Safe to run more than once.
# Task Scheduler runs this at boot as the finances user.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_user
mkdir -p "$BASE/run" "$BASE/logs"

pidfile="$BASE/run/supervisor.pid"
if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
  echo "Already running (pid $(cat "$pidfile"))."
  exit 0
fi

nohup "$SCRIPT_DIR/supervise.sh" >>"$BASE/logs/supervisor.log" 2>&1 </dev/null &
echo $! > "$pidfile"
echo "Started (pid $!). App log: $BASE/logs/app.log"
