#!/usr/bin/env bash
# Foreground launcher for the Tender Analysis app. Used by tender-analysis.service and by `tactl` (cron fallback).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
set -a
# shellcheck disable=SC1091
. "$ROOT/tender-analysis.env"
set +a
cd "$ROOT/app"
# Lower CPU and IO priority than the production services on this machine.
exec nice -n 5 ionice -c2 -n7 "$ROOT/venv/bin/python" -m uvicorn backend.app.main:app \
  --host 127.0.0.1 --port "${TENDER_PORT:-18280}"
