# Sample artifacts (optional)

Paste files here to tune LLM prompts. Nothing in this folder is required for the bot to attach and trade.

| File | Content |
|------|---------|
| `intro-bdf5a-efficient.txt` | Cours de blé (marché efficient) — WC wheat price grid, consensus 120 M€ |
| `intro-bdf5b-inefficient.txt` | Cours de blé (marché inefficient) — fast-reaction market hint |
| `intro-bdf1-ag-per.txt` | AG Blé de France — PER model, EPS consensus, earnings table |
| `intro-bdf3-harvest.txt` | Le temps des moissons — harvest quantity → BDF price grid |
| `news-lines.txt` | One news headline per line from the Trading ticker |
| `diagnose-output.json` | Output of `python -m bot.diagnose` on an open Trading tab |

Headlines in `news-lines*.txt` are used by `tests/test_news_rules.py` as regression fixtures.

Intro pastes in `intro-*.txt` are used by `tests/test_intro_parse.py` for `parse_intro_hints()`.

Scenario overlays live in `config/scenarios/{codeScenario}.json` (merged at run start).

Non-BDF rule packs (stubs until headlines are pasted): see `TODO-ASMB_SUN1.md`, `TODO-ASMB_EXP_BCT6.md`, `TODO-ASMB_NFD3.md`.
