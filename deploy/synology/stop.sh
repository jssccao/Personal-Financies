#!/bin/bash
# Stops the app and its supervisor.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_user
pidfile="$BASE/run/supervisor.pid"
if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
  kill "$(cat "$pidfile")"
  echo "Stopped."
else
  echo "Not running."
fi
