#!/usr/bin/env bash
# Deploy the Tender Analysis app to the New Pi (see docs/DEPLOY_NEWPI.md).
#
#   scripts/deploy_newpi.sh            build frontend, sync code, install deps if requirements changed, restart
#   SKIP_BUILD=1 scripts/deploy_newpi.sh   ship the existing frontend/dist
#   FORCE=1 scripts/deploy_newpi.sh        restart even while an extraction job is queued/processing
#
# Never touches data/, venv/ or tools/ on the New Pi (only installs into venv/ when requirements change).
set -euo pipefail
HOST="${NEWPI_HOST:-newpi}"
RROOT="${NEWPI_ROOT:-apps/tender-analysis}"   # relative to the remote home
REPO="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
cd "$REPO"

REV="$(git rev-parse --short HEAD) $(git rev-parse --abbrev-ref HEAD)"
[ -n "$(git status --porcelain)" ] && REV="$REV (dirty)"
echo "==> deploying $REV to $HOST:~/$RROOT"

if [ "${SKIP_BUILD:-0}" != 1 ]; then
  echo "==> building frontend"
  (cd frontend && { [ -d node_modules ] || npm ci; } && npm run build >/dev/null)
fi
[ -f frontend/dist/index.html ] || { echo "frontend/dist is missing; build it first" >&2; exit 1; }

if [ "${FORCE:-0}" != 1 ]; then
  busy="$(ssh "$HOST" "grep -lE '\"status\": \"(queued|processing)\"' ~/$RROOT/data/jobs/rubric/*/status.json 2>/dev/null || true")"
  if [ -n "$busy" ]; then
    echo "An extraction job is running on the New Pi (a restart would interrupt it):" >&2
    echo "$busy" >&2
    echo "Wait for it to finish, or re-run with FORCE=1." >&2
    exit 1
  fi
fi

echo "==> syncing code"
ssh "$HOST" "mkdir -p ~/$RROOT/app/frontend ~/$RROOT/bin ~/.config/systemd/user"
RSYNC=(rsync -az --delete --exclude __pycache__ --exclude .pytest_cache)
"${RSYNC[@]}" backend/ "$HOST:$RROOT/app/backend/"
"${RSYNC[@]}" frontend/dist/ "$HOST:$RROOT/app/frontend/dist/"
"${RSYNC[@]}" deploy/newpi/bin/ "$HOST:$RROOT/bin/"
rsync -az deploy/newpi/tender-analysis.env "$HOST:$RROOT/tender-analysis.env"
rsync -az deploy/newpi/tender-analysis.service "$HOST:.config/systemd/user/tender-analysis.service"

REQ_SHA="$(sha256sum backend/requirements.txt | cut -d' ' -f1)"
echo "==> installing and restarting"
ssh "$HOST" "bash -s -- $(printf '%q ' "$RROOT" "$REQ_SHA" "$REV")" <<'REMOTE'
set -euo pipefail
ROOT="$HOME/$1"; REQ_SHA="$2"; REV="$3"
cd "$ROOT"
chmod +x bin/*
echo "$REV deployed $(date -Is)" > app/DEPLOYED_REVISION
export UV_PYTHON_INSTALL_DIR="$ROOT/tools/python" UV_CACHE_DIR="$ROOT/tools/uv-cache"
if [ ! -x venv/bin/python ]; then
  tools/bin/uv python install --no-bin 3.12
  tools/bin/uv venv -q --python 3.12 venv
fi
if [ "$(cat venv/.requirements.sha256 2>/dev/null)" != "$REQ_SHA" ]; then
  echo "    requirements changed: installing"
  tools/bin/uv pip install -q --python venv/bin/python -r app/backend/requirements.txt
  echo "$REQ_SHA" > venv/.requirements.sha256
else
  echo "    requirements unchanged"
fi
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if systemctl --user show-environment >/dev/null 2>&1; then
  systemctl --user daemon-reload
  systemctl --user enable -q tender-analysis.service
fi
bin/tactl install-cron >/dev/null
bin/tactl deploy-restart
bin/tactl status
REMOTE
echo "==> done"
