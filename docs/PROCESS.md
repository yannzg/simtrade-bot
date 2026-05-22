# SimTrade bot — process & architecture

This document is the **source of truth** for how the bot works, what you do manually, and what we still need before news/LLM features are coded.

**Quick start (commands only):** see [README.md](../README.md).  
**Operator runbook (Terminal A / B):** [OPERATOR.md](OPERATOR.md).

---

## 1. Recommended workflow (keep this)

Your current flow is the right one for v1:

```mermaid
sequenceDiagram
  participant You
  participant Chrome as Chrome (CDP :9222)
  participant Bot as python -m bot.run

  You->>Chrome: Start Chrome with remote debugging
  You->>Chrome: Log in to SimTrade
  You->>Chrome: Open simulation → Lancer la simulation
  You->>Chrome: Trading page running (timeline playing)
  You->>Bot: python -m bot.run
  Bot->>Chrome: Attach to open tab, read market, place orders
```

| Step | Who | Action |
|------|-----|--------|
| 1 | You | Start Chrome with debugging (see §2) |
| 2 | You | Log in once in that Chrome profile |
| 3 | You | Open one simulation from the period list |
| 4 | You | Click **Lancer la simulation** and wait until **Trading** UI is visible |
| 5 | You | Optionally set timeline speed |
| 6 | Bot | `python -m bot.run` (not npm — this is Python) |
| 7 | You | When the sim ends, stop the bot (Ctrl+C), run the next sim manually |

**Auto-start (optional):** set `"auto_start_simulation": true` in `config.json` to let `bot/nav.py` click **Lancer la simulation** when the active tab is still on presentation. Default remains manual launch ([OPERATOR.md](OPERATOR.md)).

**One bot for all simulations:** same code; only session context changes (intro text, news, order types, ticker).

---

## 2. Chrome + CDP (what “use existing Chrome” means)

The bot does **not** open a separate invisible browser for login. It **attaches** to the Chrome window you already use, via the Chrome DevTools Protocol (CDP) on port `9222`.

### Terminal A — keep this running

From the project root:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --remote-debugging-port=9222 \
  --user-data-dir="$PWD/.chrome-profile"
```

- Use **only this** Chrome window for SimTrade while the bot runs.
- Log in to [simtrade.fr](https://www.simtrade.fr/) here once; cookies stay in `.chrome-profile/`.

### Terminal B — bot / diagnose

```bash
cd /path/to/simtrade-bot
source .venv/bin/activate
python -m bot.diagnose   # check selectors (Chrome must be on Trading first)
python -m bot.run        # trading loop
```

### `config.json` + `.env`

**`config.json`** (copy from `config.example.json`, gitignored):

```json
{
  "use_existing_chrome": true,
  "cdp_url": "http://127.0.0.1:9222",
  "dry_run": true
}
```

Set `dry_run: false` only when you intend real clicks on Acheter/Vendre.

**`.env`** (copy from `.env.example`, gitignored) — only if you use LLM news fallback:

| Variable | Purpose |
|----------|---------|
| `GCP_PROJECT_ID` | Vertex AI project |
| `GCP_REGION` | e.g. `us-central1` |
| `GCP_CREDENTIALS_JSON` | Path to service account JSON (e.g. `gcp-credentials.json`) |

Keyword rules in `bot/news_rules.py` do not require `.env`.

### Scenario overlays (per `codeScenario`)

After `config.json` is loaded, `bot/run.py` calls `apply_scenario_overlay(cfg, code_scenario)` using the template code from the active Trading session (e.g. `SC_BDF5B_FR_V6`).

| Layer | File | When |
|-------|------|------|
| Base | `config.json` | Your machine defaults (CDP, dry_run, global caps) |
| Overlay | `config/scenarios/{codeScenario}.json` | Auto-merged if file exists |
| Intro hints | Scenario page scrape | May tighten `rel_perf_soft_cap_eur` from expected range |

**One-command trading loop:** Chrome on Trading → `python -m bot.run`. Switching simulations = launch another sim in Chrome; no config file edit.

Shallow merge: overlay keys replace base keys. Startup logs: `{"scenario_overlay": "…", "keys": […]}`.

**Scenario matrix and field reference:** [config/scenarios/README.md](../config/scenarios/README.md)  
**New sim template:** [config/scenarios/_template.json](../config/scenarios/_template.json)

### Diagnose failed with `ECONNREFUSED 127.0.0.1:9222`

Chrome was **not** listening on port 9222 when you ran diagnose. Fix:

1. Start Terminal A (Chrome command above).
2. In that Chrome, open the **Trading** page of a running simulation.
3. Run `python -m bot.diagnose` again.

---

## 3. SimTrade page map

```mermaid
stateDiagram-v2
  [*] --> PeriodList: Certificat / Période
  PeriodList --> Presentation: Click simulation name
  Presentation --> Trading: Lancer la simulation
  Trading --> Trading: Poll news + orders
  Trading --> [*]: Simulation ends / QCM
```

| Page | URL pattern | Bot (today) | Bot (planned) |
|------|-------------|---------------|---------------|
| Period list | Certificat simulations list | — | — |
| **Présentation** (catalog intro) | `simulations_presentation.php?n=…&c=…` | — | Template text before launch |
| **Scénario** (active run instructions) | `simulations_scenario.php?idSimulation=…` | — | **Preferred** — same `idSimulation` as Trading |
| **Trading** | `simulations_trading.php?idSimulation=…` | **Yes** — read book, place orders | + news ticker |
| Actualités tab | Same sim, different tab | — | Optional extra news |

### URL parameters (important)

| Parameter | Where | Meaning |
|-----------|--------|---------|
| `c=` | Presentation URL | **Simulation template code** (fixed per exercise), e.g. `SC_BDF5B_FR_V6` |
| `n=` | Presentation URL | Type flag (`S` / `A`, etc.) |
| `no=` | Sometimes on presentation | Extra navigation index |
| `idSimulation=` | Trading + scenario URLs | **Your current run instance** — created when you click *Lancer la simulation* |

Example (same run id):

- Trading: `…/simulations_trading.php?idSimulation=10210`
- Instructions: `…/simulations_scenario.php?idSimulation=10210`

The bot loads the **scenario** page first (from `idSimulation` on the Trading tab), then falls back to **presentation** (`c=`) if needed.

`idSimulation=10200` is **your** active session for that launch, not a global counter across all users. A new launch usually gets a new id.

If you remove `idSimulation` from the trading URL, SimTrade often still works because the server associates your logged-in session with the active simulation — but the bot should **lock** the full URL (including `idSimulation`) from the tab after you start, which `bot.run` already tries to do.

**You do not need to send every trading URL** — only presentation URLs (for catalog) and “be on Trading when the bot starts.”

### Start button

Exact label: **`Lancer la simulation`** (yellow button, top and bottom of presentation page).

You click it manually → then run the bot. No change required to your habit.

---

## 4. Simulation catalog (Période 2 — information sur les marchés)

Manual order: run **one simulation at a time**, then start the bot on Trading.

| Simulation | Score | Template `c=` | Presentation URL |
|------------|-------|---------------|------------------|
| Cours de blé (marché efficient) | 100/100 | `SC_BDF5A_FR_V6` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=S&c=SC_BDF5A_FR_V6&no=8) |
| Cours de blé (marché inefficient) | 70/100 | `SC_BDF5B_FR_V6` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=S&c=SC_BDF5B_FR_V6) |
| Cours de blé | 52/100 | `ASMB_BDF6_FR_V6` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=A&c=ASMB_BDF6_FR_V6) |
| AG Blé de France | 45/100 | `SC_BDF1_FR_V6` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=S&c=SC_BDF1_FR_V6) |
| Le prix du blé | 72/100 | `SC_BDF2_FR_V6` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=S&c=SC_BDF2_FR_V6) |
| Le temps des moissons | 25/100 | `SC_BDF3_FR_V6` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=S&c=SC_BDF3_FR_V6) |
| Quand le fléau s'abat | 0/100 | `SC_BDF4_FR_V6` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=S&c=SC_BDF4_FR_V6) |
| SunCar | 0/100 | `ASMB_SUN1_US_V7` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=A&c=ASMB_SUN1_US_V7) |
| NutriFood | 0/100 | `ASMB_NFD3_US_V1` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=A&c=ASMB_NFD3_US_V1) |
| BioCellTech | 0/100 | `ASMB_EXP_BCT6_US_V1` | [link](https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_presentation.php?n=A&c=ASMB_EXP_BCT6_US_V1) |

Generic trading path (after launch):  
`https://www.simtrade.fr/SIMTRADE/J/site/simulations/simulations_trading.php?idSimulation=<your_id>`

### Scenario overlays (per code)

Risk and poll tuning per template code (merged at run start). See [config/scenarios/README.md](../config/scenarios/README.md) for the full field glossary.

| `c=` | Poll (ms) | News max qty | Max order qty | Max shares ↑ baseline | Trade interval (s) |
|------|-----------|--------------|---------------|------------------------|-------------------|
| `SC_BDF5A_FR_V6` | 600 | 250 | 300 | 250 | 6.0 |
| `SC_BDF5B_FR_V6` | 250 | 500 | 500 | 350 | 3.0 |
| `ASMB_BDF6_FR_V6` | 300 | 400 | 500 | 200 | 4.0 |
| `SC_BDF1_FR_V6` | 400 | 350 | 400 | 300 | 5.0 |
| `SC_BDF2_FR_V6` | 350 | 400 | 450 | 300 | 4.0 |
| `SC_BDF3_FR_V6` | 300 | 450 | 500 | 350 | 3.0 |
| `SC_BDF4_FR_V6` | 280 | 450 | 500 | 350 | 3.0 |
| `ASMB_SUN1_US_V7` | 300 | 350 | 400 | 200 | 4.0 |
| `ASMB_NFD3_US_V1` | 350 | 400 | 450 | 250 | 4.0 |
| `ASMB_EXP_BCT6_US_V1` | 500 | 150 | 200 | 100 | 8.0 |

---

## 5. What the bot does today vs planned

### Today (`bot/run.py` + `bot/page.py` + `bot/strategy.py`)

- Attaches to your Chrome tab on **Trading**
- Reads: cash, position, last price, order book, recent trades, gain
- Strategy: EMA / trailing rules (technical, **not** news-based)
- Can submit orders (when `dry_run: false`)

### Planned

| Feature | Input | Tool |
|---------|--------|------|
| Intro briefing | Presentation page text (once per run) | Scrape + LLM → session hints |
| News reaction | Top ticker bar on Trading | Poll DOM + LLM on **new** text only |
| Simulation profile | `c=` code | **Partially done** — `config/scenarios/{code}.json` (poll, risk caps, order types); intro tables still LLM/scrape |
| Optional auto-start | Presentation URL | Click `Lancer la simulation` |

### Hidden models (you don’t need the math upfront)

SimTrade exercises embed **pedagogical models** in the intro (PER table, wheat price → BDF, harvest quantity → BDF, etc.). The bot does **not** need the proprietary simulator source code:

- **Intro + tables** → LLM extracts structured hints (consensus €120M, PER=10, wheat price grid, …)
- **Live news** → LLM + fast keyword rules
- **Relative performance** → already tracked in `bot.run` vs baseline position

We do **not** need htttrack or full site mirrors.

---

## 6. What we still need from you (before news/LLM code)

| Priority | Item | Status |
|----------|------|--------|
| Done | Workflow: manual launch + `python -m bot.run` | ✓ |
| Done | Chrome CDP command | ✓ |
| Done | Start button: `Lancer la simulation` | ✓ |
| Done | Presentation URLs / catalog | ✓ |
| Done | Example intro text (Cours de blé) | ✓ |
| **Todo** | `python -m bot.diagnose` **with Chrome running + Trading tab open** — paste JSON output | |
| **Todo** | 5–10 **real news lines** from the ticker during a run (French) | |
| Optional | DevTools **outerHTML** of news ticker only — if bar is hard to scrape | |
| Optional | Note per sim: **allowed order types** (e.g. SunCar: MKT + LMT only) | |

Store optional paste-ins under `docs/samples/` (see [samples/README.md](samples/README.md)).

**Step-by-step DevTools guide:** [DEVTOOLS.md](DEVTOOLS.md)

### If `diagnose` fails on `typing_extensions` or broken pip

Your `.venv` may be corrupted. Recreate it once:

```bash
cd /path/to/simtrade-bot
rm -rf .venv
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

---

## 7. Special cases (per simulation)

| Simulation | Extra rule for future bot |
|------------|---------------------------|
| Efficient vs inefficient wheat | Inefficient → react faster to news; efficient → prices may already reflect news |
| AG Blé de France | PER model: price ≈ 10 × earnings per share (table on intro) |
| Le prix du blé | Map international wheat price → BDF (WC table on intro) |
| Le temps des moissons | Harvest quantity (Mt) → BDF |
| Quand le fléau s'abat | Wheat price **and** quantity |
| SunCar | CEO + public tender; win ≈ €120 / lose ≈ €80 |
| NutriFood | AG profit, donation %, HCI, sustainability index |
| BioCellTech | **Blue** ticker = inside info (illegal to trade before public); **black** = public |

---

## 8. Repository layout (target)

```
simtrade-bot/
  README.md              # install + run (short)
  docs/
    PROCESS.md           # this file
    samples/             # your pasted intros / news (optional)
  bot/
    run.py               # main loop
    page.py              # Trading DOM read/write
    strategy.py          # technical strategy
    diagnose.py          # selector check
    nav.py               # optional auto_start_simulation → Lancer la simulation
    # news.py            # (planned) ticker
    # llm.py             # (planned) intro + news
  config.json            # local (gitignored)
  config.example.json
  config/scenarios/      # per codeScenario overlays + README matrix
  .env                   # GCP for LLM news (gitignored)
  .env.example
```

---

## 9. Post-run audit (`artifacts/run-*.jsonl`)

When `run_log_enabled` is true (default in `config.example.json`), each simulation writes an append-only JSONL file:

`artifacts/run-{idSimulation}.jsonl`

Events are emitted from `bot/run.py` via `RunLogger` (`bot/run_log.py`). After a run, summarize what happened:

```bash
python scripts/postmortem.py artifacts/run-10525.jsonl
```

The script prints:

| Section | Source events |
|---------|----------------|
| Session + exit summary | `session`, `run_summary` |
| News timeline | `news_new` |
| Rule vs LLM | `news_decision` (`source`: `rule` / `llm` / `hold`) |
| Orders | `order_intent`, `order_placed` |
| Guards / skips | `rel_perf_guard`, `skip_buy` |
| Relative performance curve | `snap` (sparkline + min/max/last) |

Logged event kinds (non-exhaustive): `session`, `news_new`, `decide` (technical), `news_decision`, `rel_perf_guard`, `skip_buy`, `order_intent`, `order_placed`, `snap`, `stop_bot`, `run_summary`.

`artifacts/` is gitignored; keep sample logs locally or copy a run file before switching sims.

---

## 10. Grading reminder (why the bot optimizes relative performance)

From SimTrade intros:

- **70%** — relative performance: gain *with* your trades minus gain *without* trades (do-nothing baseline)
- **15%** — activity: launch, finish, ≥1 order
- **15%** — end QCM (human only)

The bot’s baseline tracking in `run.py` targets the 70% component; you still answer the QCM yourself.

---

## 11. Ethics & course rules

Use automation only if allowed by your course and SimTrade’s code of conduct. This repo is for learning; insider-trading simulations (BioCellTech) are designed to teach **not** trading on blue (private) information before public disclosure.
