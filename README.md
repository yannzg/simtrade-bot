# simtrade-bot

UI automation bot (training use) for [Simtrade](https://www.simtrade.fr/). It reads the simulator page and can place buy/sell orders according to a simple strategy.

**Full workflow, simulation list, Chrome setup, and roadmap:** [docs/PROCESS.md](docs/PROCESS.md)  
**How to copy news / HTML from DevTools:** [docs/DEVTOOLS.md](docs/DEVTOOLS.md)

## Important

- Use only on simulations/contexts where automation is allowed by the platform’s rules.
- Default is **dry-run** (no clicks on Buy/Sell). You must explicitly disable it.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
cp config.example.json config.json
```

**News LLM (optional, GCP Vertex / Gemini):**

```bash
cp .env.example .env
# Edit .env: GCP_PROJECT_ID, GCP_REGION=us-central1, GCP_CREDENTIALS_JSON=gcp-credentials.json
# Place service account JSON at gcp-credentials.json (gitignored); enable Vertex AI API on the project.
```

Default model: `gemini-2.5-flash` (override in `config.json` → `llm_news_model`). Keyword news rules work without GCP.

If `diagnose` fails with `typing_extensions`, `coreBundle`, or `Connection closed while reading from the driver`, run:

```bash
bash scripts/fix-venv.sh
```

## Run (one command per session)

Per-simulation tuning lives in `config/scenarios/{codeScenario}.json` — merged automatically when the bot reads your Trading tab (no manual switch in `config.json`).

| Step | Action |
|------|--------|
| 1 | Start Chrome with CDP (keep this window open): see command below |
| 2 | Log in to SimTrade, open a simulation, click **Lancer la simulation**, wait for **Trading** |
| 3 | `python -m bot.diagnose` (optional, verify selectors) |
| 4 | `python -m bot.run` — overlay applies from `codeScenario` |

```bash
python -m bot.run
```

Set `dry_run: false` in `config.json` only when reads and logic look correct.

## Diagnose (check selectors)

Before enabling real clicks, make sure the bot can read the page:

```bash
python -m bot.diagnose
```

## Chrome + config

Use **existing Chrome** (recommended): in `config.json` set `"use_existing_chrome": true` and `"cdp_url": "http://127.0.0.1:9222"`.

From the project root, start Chrome (macOS example):

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --remote-debugging-port=9222 \
  --user-data-dir="$PWD/.chrome-profile"
```

Log in once in that profile; cookies persist in `.chrome-profile/`.

**Scenario overlays:** see [config/scenarios/README.md](config/scenarios/README.md) for the matrix and [docs/PROCESS.md](docs/PROCESS.md) for the full workflow.

