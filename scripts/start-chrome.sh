#!/usr/bin/env bash
# Start Chrome with CDP for simtrade-bot (macOS). Run from project root.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [[ ! -x "$CHROME" ]]; then
  echo "Google Chrome not found at $CHROME" >&2
  exit 1
fi
exec "$CHROME" \
  --remote-debugging-port=9222 \
  --user-data-dir="$ROOT/.chrome-profile"
