# Operator runbook (≤ 1 page)

One SimTrade session = **Terminal A** (Chrome) + **Terminal B** (bot). Restart the bot after each simulation; keep Chrome running.

## Copy-paste workflow

**Terminal A** — from project root, start Chrome once and leave it open:

```bash
cd /path/to/simtrade-bot
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --remote-debugging-port=9222 \
  --user-data-dir="$PWD/.chrome-profile"
```

Or: `bash scripts/start-chrome.sh`

In that Chrome window only:

1. Log in at [simtrade.fr](https://www.simtrade.fr/) (certificat / period list).
2. Open a simulation from the list (presentation page).
3. Click **Lancer la simulation** and wait until **Trading** is visible (`Passer un ordre`, carnet, news bar).
4. **Start the timeline** (play / vitesse) so prices load — `Dernier cours` must show a number, not `...`.
5. Optional: set timeline speed.

**Terminal B** — bot (new shell, same project):

```bash
cd /path/to/simtrade-bot
source .venv/bin/activate
cp config.example.json config.json   # once
python -m bot.diagnose               # optional; Trading tab must be open
python -m bot.run
```

Set `"dry_run": false` in `config.json` only after diagnose is OK. Per-sim tuning is automatic via `config/scenarios/{codeScenario}.json`.

**Next simulation:** stop bot (Ctrl+C) → in Chrome launch the next sim → run `python -m bot.run` again. Do not close Terminal A Chrome.

## Troubleshooting

| Symptom | Cause | Fix |
|---------|--------|-----|
| `ECONNREFUSED 127.0.0.1:9222` | Chrome not started with CDP | Run Terminal A command; use only that Chrome window |
| `missing cash/position` / wrong page | Tab is analysis or certificat, not Trading | Open **Trading** for a **running** sim; avoid `statutSimulation=FN` analysis URL |
| Bot on analysis page | Simulation finished (`FN`) | Start a new run with **Lancer la simulation** |
| Certificat / login errors | Wrong profile or session expired | Log in again in `.chrome-profile` Chrome; check course certificat access |
| Bot attaches to wrong tab | Multiple SimTrade tabs | Close extra tabs; keep one **Trading** tab with `idSimulation=` in URL |
| No news / no orders | `dry_run: true` or empty ticker | Wait for headlines; check `news_trading_enabled` in config |
| Blank charts, `Dernier cours : ...` | Sim not started or bot reloaded page | Click **Lancer la simulation**, let timeline run; keep `reload_on_empty_snap: false` |
| Chrome feels frozen when bot starts | Old 60s wait + heavy page scraping | Fixed: 12s light probe; set `sim_ready_wait_s: 0` to skip; `startup_form_diag: false` |

## Optional auto-start

`config.json`: `"auto_start_simulation": true` — bot clicks **Lancer la simulation** if the active tab is still on presentation. Default `false`; manual launch stays the recommended path.

## More detail

- Architecture & catalog: [PROCESS.md](PROCESS.md)
- DevTools / samples: [DEVTOOLS.md](DEVTOOLS.md)
- Commands: [README.md](../README.md)
