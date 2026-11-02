#!/usr/bin/env bash
# Runs ON the server, after the new code has been fast-forwarded into place.
#
#   bash deploy/deploy.sh <previous-commit>
#
# Installs what the new code needs, restarts the app, and waits for /health. If the app does
# not come up, it puts the previous commit back and restarts that, then exits non-zero so the
# pipeline goes red instead of leaving a dead backend behind a green tick.
set -euo pipefail

PREVIOUS="${1:-}"
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:$PATH"
cd "$APP_DIR"

restart() {
  pm2 startOrReload deploy/ecosystem.config.cjs --update-env
  pm2 save >/dev/null
}

healthy() {
  # Cold start imports a lot and the box is small: give it a minute and a half.
  for _ in $(seq 1 45); do
    if curl -fsS -m 3 http://127.0.0.1:8000/health >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  return 1
}

echo "deploying $(git rev-parse --short HEAD)"
uv pip install --quiet --python venv/bin/python -r requirements.txt

restart
if healthy; then
  echo "healthy on $(git rev-parse --short HEAD)"
  exit 0
fi

echo "NOT healthy after deploy - recent log:"
pm2 logs orgos-backend --lines 40 --nostream || true

if [ -n "$PREVIOUS" ] && [ "$PREVIOUS" != "$(git rev-parse HEAD)" ]; then
  echo "rolling back to $PREVIOUS"
  git reset --hard "$PREVIOUS"
  uv pip install --quiet --python venv/bin/python -r requirements.txt || true
  restart
  if healthy; then echo "rolled back and healthy"; else echo "rollback is not healthy either"; fi
fi
exit 1
