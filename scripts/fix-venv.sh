#!/usr/bin/env bash
# Fix broken .venv (missing typing_extensions, pip, or playwright coreBundle).
set -euo pipefail
cd "$(dirname "$0")/.."

echo "Removing old .venv..."
rm -rf .venv

echo "Creating venv with python3.12..."
python3.12 -m venv .venv

source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chromium

echo "Verifying playwright driver..."
test -f .venv/lib/python3.12/site-packages/playwright/driver/package/lib/coreBundle.js

echo "Verifying imports..."
python -c "import typing_extensions, pydantic; from playwright.async_api import Browser, async_playwright; print('OK')"

echo ""
echo "Done. Next:"
echo "  1) Start Chrome with remote debugging (see docs/PROCESS.md)"
echo "  2) Open SimTrade Trading tab"
echo "  3) python -m bot.diagnose"
