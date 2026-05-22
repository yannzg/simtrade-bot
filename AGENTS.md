# AGENTS.md — simtrade-bot

Instructions for AI agents working in this repository. Read this before changing code or suggesting architecture.

## North star (read this first)

**Primary goal: maximize relative gain during each SimTrade simulation to achieve the best possible grade.**

On SimTrade, the score that matters most is **relative performance** (~70% of the grade):

- **Relative gain** = portfolio value *with* your trades minus portfolio value *without* trades (the “do nothing” baseline from the first snapshot).
- The bot already logs this as `rel_perf_eur` in `bot/run.py` and biases trades around a baseline position in `bot/strategy.py`.

Secondary grade components (mostly human):

- **Activity** (~15%): start simulation, finish, place ≥1 order.
- **End QCM** (~15%): answered manually after the run.

Every feature, strategy tweak, and trade decision should be judged by whether it **increases `rel_perf_eur` over the simulation**, not by absolute P&L alone or trade count for its own sake.

## What this project is

Python + Playwright bot for [SimTrade](https://www.simtrade.fr/) **training simulations**. It attaches to a real Chrome session (CDP), reads the **Trading** page (French UI), and places buy/sell orders.

- **Not** a generic trading platform — DOM selectors and flows are SimTrade-specific.
- **Not** production finance software — pedagogical sims with scripted news and hidden models.
- **One codebase** for all simulations; only session context changes (intro goals, news, ticker, allowed order types, template code `c=`).

Deeper workflow, simulation catalog, and roadmap: **[docs/PROCESS.md](docs/PROCESS.md)**.  
DevTools capture guide: **[docs/DEVTOOLS.md](docs/DEVTOOLS.md)**.  
Commands only: **[README.md](README.md)**.

## Recommended operator workflow

1. Start Chrome with remote debugging (`--remote-debugging-port=9222`, project `.chrome-profile`).
2. Log in to SimTrade, open a simulation, click **Lancer la simulation**, wait for **Trading** UI.
3. Run `python -m bot.diagnose` (selectors) then `python -m bot.run`.
4. Keep `dry_run: true` until reads and logic are verified; then `dry_run: false` for real clicks.

The bot **does not** need to auto-login or auto-start every sim in v1; it expects an already-running **Trading** tab. Auto-navigation from the intro/presentation page is **planned**, not required today.

## Architecture (where to change what)

| Module | Role |
|--------|------|
| `bot/run.py` | Main loop: snapshot, news poll, baseline/`rel_perf_eur`, protective orders, strategy, `place_order` |
| `bot/page.py` | DOM: `read_snapshot`, `read_news_ticker`, `place_order`, `ensure_on_trading_page` |
| `bot/strategy.py` | Technical decisions (EMA, trailing sell, bounce buy); optional target-position overlay for relative perf |
| `bot/parse.py` | French number parsing (euros, quantities) |
| `bot/config.py` | `config.json` loading |
| `bot/diagnose.py` | Selector / connectivity check — run before trusting production clicks |

**Planned** (see PROCESS.md §5): `nav.py` (presentation + start), `news.py` (ticker dedupe + rules/LLM), `llm.py` (intro briefing + ambiguous headlines), per-`c=` simulation profiles.

## Decision stack (target design)

Optimize in this order when implementing or reviewing changes:

1. **Relative performance** — Does the change improve expected `rel_perf_eur` vs holding the baseline position?
2. **News & instructions** — Many sims are won by reacting to the **ticker** (`#ticker01`) and intro goals faster than manual play. Poll on change; use fast keyword rules first; LLM only on **new** text when rules are insufficient.
3. **Risk** — Stop-loss / take-profit (`protective_orders_enabled` in config) protect relative gain after entry; do not disable without reason.
4. **Technical alpha** — EMA / range / trailing logic in `strategy.py` fills gaps when news is quiet; should not fight clear news signals.
5. **Execution** — Correct order types per sim (`allowed_order_types`), spread-aware LIM vs MAR, respect `min_trade_interval_s` and `signal_persistence` unless news urgency overrides (future config).

**Split responsibilities:**

- **Playwright** — deterministic clicks, forms, navigation (no hallucinated UI).
- **LLM** — intro page text and varied French headlines only when needed; never on every poll.

## Simulation-specific notes

When adding logic, check PROCESS.md §7. Examples:

- **Efficient vs inefficient wheat** — inefficient markets may need faster news reaction.
- **SunCar** — tender outcome bands (~€120 win / ~€80 lose).
- **BioCellTech** — **blue** ticker = private/illegal to trade early; **black** = public.
- **AG Blé / harvest / price tables** — intro tables map fundamentals → fair value hints (scrape + structure, not full simulator source).

Template code `c=` in presentation URLs identifies the exercise; `idSimulation=` in the trading URL is the **current run instance**. Intro text for an active run is read from `simulations_scenario.php?idSimulation=…` (same id as Trading), with fallback to `simulations_presentation.php?c=…`.

## Coding guidelines for agents

- **Minimize scope** — Smallest change that improves relative performance or unblocks news/intro features.
- **Match existing style** — async Playwright, dataclasses, JSON log lines, French UI strings, `dry_run` default safe.
- **Preserve safety** — Default `dry_run: true` in examples; never remove ethics/course-rule reminders from docs.
- **Stability** — Prefer `use_existing_chrome: true` + locked trading URL; avoid re-picking tabs every loop (see `run.py` comments).
- **Verify** — After selector or form changes, mention `python -m bot.diagnose` with Chrome on Trading.
- **Do not** commit `config.json` (local secrets/settings); use `config.example.json`.
- **Do not** add heavy dependencies without need; venv issues are fixed via `scripts/fix-venv.sh`.

## Metrics and logging

When evaluating a run or proposing strategy changes, use:

- `rel_perf_eur` — main success metric
- `baseline_cash`, `baseline_pos`, `target_pos` — do-nothing reference
- `news_new` / `news_count` — ticker capture (accumulate over run)
- `decide` reason strings — why hold/buy/sell

Improving log clarity for relative gain is encouraged; gaming activity score with useless orders is discouraged.

## Ethics

Use automation only where the course and SimTrade rules allow. Simulations that teach insider trading (e.g. BioCellTech blue news) exist to teach **compliance** — do not automate trading on non-public information before public disclosure.

## Quick commands

```bash
source .venv/bin/activate
python -m bot.diagnose
python -m bot.run
bash scripts/fix-venv.sh   # if playwright/typing_extensions break
```

## Source of truth order

1. This file — agent goals and constraints  
2. `docs/PROCESS.md` — architecture, catalog, planned features, grading breakdown  
3. Code in `bot/` — actual behavior today  
4. `docs/samples/` — user-pasted intros and news lines for tuning rules/LLM  

When docs and code disagree, **fix the code or update PROCESS.md**; update this file only if agent-facing goals change.
