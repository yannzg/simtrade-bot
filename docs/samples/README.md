# Sample artifacts (optional)

Paste files here to tune LLM prompts. Nothing in this folder is required for the bot to attach and trade.

| File | Content |
|------|---------|
| `intro-cours-ble.txt` | Full presentation page text (any simulation) |
| `news-lines.txt` | One news headline per line from the Trading ticker |
| `diagnose-output.json` | Output of `python -m bot.diagnose` on an open Trading tab |

Headlines in `news-lines*.txt` are used by `tests/test_news_rules.py` as regression fixtures.

Scenario overlays live in `config/scenarios/{codeScenario}.json` (merged at run start).
