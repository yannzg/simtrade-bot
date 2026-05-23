#!/usr/bin/env bash
# Fix broken .venv (missing typing_extensions, pip, or playwright coreBundle).
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON_BIN="${PYTHON_BIN:-python3.12}"

echo "Removing old .venv..."
rm -rf .venv

echo "Creating venv with $PYTHON_BIN..."
"$PYTHON_BIN" -m venv .venv

source .venv/bin/activate
pip install --upgrade pip || true
python -m pip install \
  --use-deprecated=legacy-certs \
  --disable-pip-version-check \
  --trusted-host pypi.org \
  --trusted-host files.pythonhosted.org \
  -r requirements.txt

if [[ "${INSTALL_PLAYWRIGHT_BROWSER:-0}" == "1" ]]; then
  python -m playwright install chromium
else
  echo "Skipping Playwright browser download; bot attaches to existing Chrome via CDP."
fi

echo "Verifying playwright driver..."
python - <<'PY'
from pathlib import Path
import playwright

driver = Path(playwright.__file__).parent / "driver" / "package" / "lib" / "coreBundle.js"
if not driver.is_file():
    raise SystemExit(f"Missing Playwright driver bundle: {driver}")
print(driver)
PY

echo "Verifying imports..."
python -c "import typing_extensions, pydantic; from playwright.async_api import Browser, async_playwright; print('OK')"

echo ""
echo "Done. Next:"
echo "  1) Start Chrome with remote debugging (see docs/PROCESS.md)"
echo "  2) Open SimTrade Trading tab"
echo "  3) python -m bot.diagnose"
