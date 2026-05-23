# Per-simulation config overlays

When the bot starts, it loads `config.json`, reads `codeScenario` from the Trading session, then merges **`config/scenarios/{codeScenario}.json`** if that file exists (see `apply_scenario_overlay` in `bot/config.py`).

You do **not** edit `config.json` when switching simulations — launch the sim in Chrome, run `python -m bot.run`, and the matching overlay applies automatically.

## One-command run (after setup)

```bash
source .venv/bin/activate
cp config.example.json config.json   # once
cp .env.example .env                 # once, if using LLM news
python -m bot.run                    # overlay picked from active sim
```

Chrome must already be on the **Trading** tab for the simulation you want (see [README.md](../../README.md) and [docs/PROCESS.md](../../docs/PROCESS.md)).

## Scenario matrix

Values below are **overlay-only** (merged on top of your `config.json`). Empty cells mean “inherit from base config”.

| `codeScenario` | Simulation | Poll (ms) | `news_max_order_qty` | `max_order_qty` | `max_shares_above_baseline` | `min_trade_interval_s` | Notes |
|----------------|------------|-----------|----------------------|-----------------|-----------------------------|------------------------|-------|
| `SC_BDF5A_FR_V6` | Cours de blé (efficient) | 600 | 250 | 300 | 250 | 6.0 | Slower loop; `signal_persistence: 2` — prices often already reflect news |
| `SC_BDF5B_FR_V6` | Cours de blé (inefficient) | 250 | 500 | 500 | 350 | 3.0 | Fast ticker reaction |
| `ASMB_BDF6_FR_V6` | Cours de blé (assessment) | 300 | 400 | 500 | 200 | 4.0 | Tighter baseline cap |
| `SC_BDF6B_FR_V6` | (test / dev wheat ~120€) | 300 | 400 | 500 | 200 | 4.0 | BDF rules + `momentum_threshold` 0.015, `sell_trail_pct` 0.012, `position_band_qty` 400 |
| `SC_BDF1_FR_V6` | AG Blé de France | 400 | 350 | 400 | 300 | 5.0 | PER / earnings headlines |
| `SC_BDF2_FR_V6` | Le prix du blé | 350 | 400 | 450 | 300 | 4.0 | Wheat price → BDF table |
| `SC_BDF3_FR_V6` | Le temps des moissons | 300 | 450 | 500 | 350 | 3.0 | Harvest Mt headlines — act fast |
| `SC_BDF4_FR_V6` | Quand le fléau s'abat | 280 | 450 | 500 | 350 | 3.0 | Price + quantity news |
| `ASMB_SUN1_US_V7` | SunCar | 300 | 350 | 400 | 200 | 4.0 | `allowed_order_types`: LIM, MAR; tender bands ~€120 / ~€80 |
| `ASMB_NFD3_US_V1` | NutriFood | 350 | 400 | 450 | 250 | 4.0 | AG / consensus / sustainability news |
| `ASMB_EXP_BCT6_US_V1` | BioCellTech | 500 | 150 | 200 | 100 | 8.0 | Small sizes; higher LLM confidence — **do not** trade on blue (private) ticker |

Full catalog links: [docs/PROCESS.md §4](../../docs/PROCESS.md#4-simulation-catalog-période-2--information-sur-les-marchés).

## Overlay field reference

Copy [`_template.json`](_template.json) to `{codeScenario}.json` and adjust. Only keys that exist on `BotConfig` are valid (invalid keys will crash startup).

| Field | Purpose |
|-------|---------|
| `poll_interval_ms` | Main loop sleep — lower = faster news/price reaction (more CPU) |
| `max_order_qty` | Cap per technical or news order |
| `news_max_order_qty` | Cap for news-driven orders only (falls back to `max_order_qty` if omitted) |
| `max_shares_above_baseline` | Limit extra shares vs do-nothing baseline (relative perf) |
| `position_band_qty` | Allowed deviation from target position before bias |
| `min_trade_interval_s` | Minimum seconds between any two orders |
| `signal_persistence` | Technical signal must repeat N polls before acting |
| `news_signal_persistence` | News rule match must repeat N polls (usually `1`) |
| `news_rules_enabled` / `llm_fallback_enabled` | Toggle keyword rules vs Vertex Gemini |
| `llm_min_confidence` | Minimum LLM confidence to act on ambiguous headlines |
| `allowed_order_types` | Subset of `MAR`, `LIM`, `ML`, `ASD`, `APD` allowed for this sim |
| `protective_orders_enabled` | Stop / take-profit automation (often off for relative-perf sims) |
| `expected_rel_max_eur` | Notation grading ceiling for this sim (10k, 30k, …); used if intro scrape fails |
| `rel_perf_soft_cap_eur` / `rel_perf_floor_eur` | Legacy fallback cap / floor vs do-nothing baseline |
| `rel_perf_stop_bot_eur` | Exit bot entirely if relative perf below threshold |

JSON does not support comments. Use this table (or duplicate `_template.json`) when authoring a new overlay.

## Adding a new simulation

1. Launch the sim once; note `codeScenario` in the bot startup log (`session.code_scenario`).
2. `cp config/scenarios/_template.json config/scenarios/YOUR_CODE.json`
3. Tune poll interval and risk caps from the matrix above (similar sim type).
4. Add a row to the matrix in this file and in [docs/PROCESS.md](../../docs/PROCESS.md#scenario-overlays-per-code).
5. Optional: paste sample headlines under `docs/samples/` and extend `tests/test_news_rules.py`.

## Merge behavior

- Base: `config.json` (local, gitignored).
- Overlay: shallow merge — overlay keys **replace** base keys; nested objects are not deep-merged.
- Missing file: no overlay; base config only.
- Log line: `{"scenario_overlay": "SC_BDF5B_FR_V6", "keys": [...]}` on stdout when applied.
