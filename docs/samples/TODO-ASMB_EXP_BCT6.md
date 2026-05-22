# TODO: BioCellTech news rule pack (`ASMB_EXP_BCT6_US_V1`)

No ticker samples yet. Paste headlines here to implement `match_bio_rules()` in `bot/news_rules.py`.

## What to collect

1. Copy headlines to `docs/samples/news-lines-bio.txt` — **mark blue vs black** (private vs public) per line.
2. Paste intro once as `docs/samples/intro-bio.txt` from the presentation page.
3. Do **not** add rules that buy/sell on blue (inside) information before public disclosure.

## Implementation checklist

- [ ] `docs/samples/news-lines-bio.txt` with color notes
- [ ] `match_bio_rules()`: `hold` on private/blue patterns; bullish/bearish only on black/public lines
- [ ] Tests with `code_scenario="ASMB_EXP_BCT6_US_V1"`
- [ ] Keep `llm_min_confidence` high in overlay; small `news_max_order_qty`

## Stub behavior today

Unmatched BioCellTech headlines → `None` → LLM (must respect compliance in prompt). Prefer explicit `hold` rules once samples exist.
