# TODO: SunCar news rule pack (`ASMB_SUN1_US_V7`)

No ticker samples yet. Paste headlines here to implement `match_sun_rules()` in `bot/news_rules.py`.

## What to collect

1. Run SunCar with Chrome on **Trading**; copy 5–10 lines from the news bar into `docs/samples/news-lines-sun.txt` (one headline per line).
2. Note tender outcome headlines (win ~€120 / lose ~€80 per intro).
3. Allowed order types for this sim: `LIM`, `MAR` (see `config/scenarios/ASMB_SUN1_US_V7.json`).

## Implementation checklist

- [ ] Add `docs/samples/news-lines-sun.txt`
- [ ] Implement `match_sun_rules()` (OPA/tender accept/reject, CEO statements)
- [ ] Add cases to `tests/test_news_rules.py` with `code_scenario="ASMB_SUN1_US_V7"`
- [ ] Tune overlay if fast reaction needed (`poll_interval_ms`, `news_signal_persistence: 1`)

## Stub behavior today

`match_news_rules()` returns `None` for unmatched SunCar headlines → LLM fallback when enabled.
