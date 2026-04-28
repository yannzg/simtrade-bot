# simtrade-bot

UI automation bot (training use) for a (Simtrade)[https://www.simtrade.fr/]. It reads the simulator page and can place buy/sell orders according to a simple strategy.

## Important

- Use only on simulations/contexts where automation is allowed by the platform’s rules.
- Default is **dry-run** (no clicks on Buy/Sell). You must explicitly disable it.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

## Run

1) Edit `config.json` (start from `config.example.json`).

2) Run:

```bash
python -m bot.run
```

## Diagnose (check selectors)

Before enabling real clicks, make sure the bot can read the page:

```bash
python -m bot.diagnose
```

## Tips for stability

- Run with `headless=false` initially.
- If the site is behind SSO or requires a login, prefer `use_existing_chrome=true` and start Chrome with remote debugging:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --remote-debugging-port=9222 \
  --user-data-dir="$PWD/.chrome-profile"
```

Then log in manually once, and run the bot.

