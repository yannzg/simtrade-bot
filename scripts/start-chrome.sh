#!/usr/bin/env bash
# Start Chrome with CDP for simtrade-bot (macOS). Run from project root.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PROFILE="$ROOT/.chrome-profile"
PORT="${SIMTRADE_CDP_PORT:-9222}"
LOG_DIR="$ROOT/artifacts"
LOG_FILE="$LOG_DIR/chrome.log"

if [[ ! -x "$CHROME" ]]; then
  echo "Google Chrome not found at $CHROME" >&2
  exit 1
fi

if command -v lsof >/dev/null 2>&1; then
  existing_pid="$(lsof -nP -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -n 1 || true)"
  if [[ -n "$existing_pid" ]]; then
    echo "Chrome remote debugging is already listening on http://127.0.0.1:$PORT (pid $existing_pid)."
    echo "Use the open Chrome window, then run: python -m bot.diagnose"
    exit 0
  fi
fi

lock_path="$PROFILE/SingletonLock"
if [[ -L "$lock_path" ]]; then
  lock_target="$(readlink "$lock_path" || true)"
  lock_pid="${lock_target##*-}"
  if [[ "$lock_pid" =~ ^[0-9]+$ ]] && kill -0 "$lock_pid" 2>/dev/null; then
    echo "Chrome profile is already locked by pid $lock_pid: $PROFILE" >&2
    echo "Close that Chrome window or stop it with:" >&2
    echo "  pkill -f '$PROFILE'" >&2
    echo "Then rerun: bash scripts/start-chrome.sh" >&2
    exit 1
  else
    echo "Removing stale Chrome profile lock: $lock_target"
    rm -f "$PROFILE"/SingletonLock "$PROFILE"/SingletonCookie "$PROFILE"/SingletonSocket
  fi
fi

mkdir -p "$LOG_DIR"
echo "Starting Chrome with remote debugging on http://127.0.0.1:$PORT"
echo "Chrome logs: $LOG_FILE"

if [[ "$(uname -s)" == "Darwin" ]] && command -v open >/dev/null 2>&1; then
  open -na "Google Chrome" --args \
    --remote-debugging-port="$PORT" \
    --user-data-dir="$PROFILE" \
    --no-first-run \
    --no-default-browser-check \
    >"$LOG_FILE" 2>&1
else
  nohup "$CHROME" \
    --remote-debugging-port="$PORT" \
    --user-data-dir="$PROFILE" \
    --no-first-run \
    --no-default-browser-check \
    >"$LOG_FILE" 2>&1 &
fi

for _ in {1..20}; do
  if command -v lsof >/dev/null 2>&1; then
    chrome_pid="$(lsof -nP -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -n 1 || true)"
    if [[ -n "$chrome_pid" ]]; then
      echo "Chrome started in background (pid $chrome_pid)."
      echo "Open SimTrade in that Chrome window, then run: python -m bot.diagnose"
      exit 0
    fi
  fi
  sleep 0.25
done

echo "Chrome did not start listening on port $PORT. Last log lines:" >&2
tail -n 40 "$LOG_FILE" >&2 || true
exit 1
