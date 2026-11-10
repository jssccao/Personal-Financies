#!/bin/bash
# Nightly database backup. Task Scheduler runs this daily as the finances user.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_user
cd "$BASE"
"$BASE/venv/bin/finances" backup --keep 30 >>"$BASE/logs/backup.log" 2>&1
