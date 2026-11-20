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

# THE BROWSER THE DESIGNER DRAWS WITH. The Railway image installed Chromium; this box never got
# it, so /health/renderer said false and every branded creative fell back to the PIL composer,
# failed its own QA and shipped no image. The site capture behind a brand's palette needs it too.
# A no-op when this Playwright's Chromium is already here; never fails the deploy. The headless
# shell alone: launch() runs headless, and the full browser is ~400MB more on a small disk.
venv/bin/python -m playwright install --only-shell chromium >/dev/null 2>&1 \
  || echo "::warning::Chromium download failed - branded creatives fall back to the PIL composer"
if ! venv/bin/python -c "from playwright.sync_api import sync_playwright as s
with s() as p: p.chromium.launch().close()" >/dev/null 2>&1; then
  # Its system libraries need root, once. -n: a box without passwordless sudo warns, never hangs.
  sudo -n "$APP_DIR/venv/bin/python" -m playwright install-deps chromium >/dev/null 2>&1 \
    || echo "::warning::Chromium cannot launch and its system libraries could not be installed"
fi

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
