from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel


class BotConfig(BaseModel):
    url: str
    headless: bool = False
    slow_mo_ms: int = 30
    poll_interval_ms: int = 500  # tighter loop for live micro-changes

    dry_run: bool = True

    use_existing_chrome: bool = False
    cdp_url: str = "http://127.0.0.1:9222"

    max_order_qty: int = 200
    max_position_qty: int = 2000
    min_cash_reserve_eur: float = 200.0

    # Relative-performance objective:
    # SimTrade ranks by performance vs "no orders". A strong approach is to trade
    # around a baseline position (usually your initial shares) to harvest swings
    # while staying close to the do-nothing exposure.
    target_position_qty: int | None = None  # default: initial position on first snapshot
    position_band_qty: int = 300  # allowed deviation from target position before forcing buy/sell bias
    # Relative perf: do-nothing keeps starting cash + shares. Don't deploy all cash into extra shares.
    max_shares_above_baseline: int = 350

    # EMA sensitivity: fast reacts quickly, slow anchors the trend
    fast_ema_alpha: float = 0.4
    slow_ema_alpha: float = 0.15

    # Minimum EMA crossover signal to act — must be > typical half-spread to be profitable.
    # Sim spread is ~5-10%, so require at least 2% signal to justify trading.
    momentum_threshold: float = 0.02

    # Relative spread above which limit orders are used (set high to mostly use MAR)
    spread_threshold: float = 0.15

    # Which order types the strategy is allowed to use when choosing automatically.
    # Supported by the bot: MAR, LIM, ML, ASD, APD.
    # Note: ASD/APD require "Seuil"/"Limite" fields and are typically used for stop orders.
    allowed_order_types: list[str] = ["ML", "LIM", "MAR"]

    # --- Protective orders (optional) ---
    # If enabled, when holding a position the bot will place:
    # - a stop order (ASD or APD) based on entry_price and stop_loss_pct
    # - optionally a take-profit limit order (LIM) based on entry_price and take_profit_pct
    # Stop orders on every loop often hurt SimTrade relative-performance sims.
    protective_orders_enabled: bool = False
    stop_order_type: str = "ASD"  # "ASD" (stop market) or "APD" (stop-limit)
    # For APD (stop-limit), set the limit slightly BELOW the trigger for sells so it still fills.
    # Example: 0.003 means limit = trigger * (1 - 0.003).
    stop_limit_offset_pct: float = 0.003
    take_profit_order_enabled: bool = True

    # Stop-loss: exit full position if price falls this % below tracked entry price
    stop_loss_pct: float = 0.05

    # Take-profit: lock gains when price rises this % above entry (should be >= spread)
    take_profit_pct: float = 0.04

    # Minimum seconds between any two trades (prevents overtrading / spread bleed)
    min_trade_interval_s: float = 2.0

    # Number of consecutive polls the technical signal must repeat before acting
    signal_persistence: int = 1

    # News headlines act faster (1 = trade on first poll with a news rule match)
    news_signal_persistence: int = 1
    news_trading_enabled: bool = True

    # Minimum number of recent prices required before the strategy acts
    min_prices: int = 8

    # Hard price guards for technical strategy (BDF ~120€ needs ~120 not 11).
    # When auto_price_bounds=true, scaled from live price on first snapshot.
    auto_price_bounds: bool = True
    buy_max_price: float = 9999.0
    sell_min_price: float = 0.0

    # Delay before clicking Acheter/Vendre (0 = fastest)
    pre_order_delay_ms: int = 200

    # After a real submit, re-read cash/position to detect silent failures.
    order_verify_enabled: bool = True

    # Read Présentation page once at start (side tab) for expected rel. perf range + objective.
    read_intro_at_start: bool = True

    # Optimize for SimTrade relative performance (70% of grade).
    rel_perf_focus: bool = True
    # Notation max for THIS scenario (fallback when intro scrape fails). Varies per sim — see config/scenarios/.
    expected_rel_min_eur: float | None = None
    expected_rel_max_eur: float | None = None
    # Legacy fallback if expected_rel_max_eur unset (do not assume 30k globally).
    rel_perf_soft_cap_eur: float = 8500.0
    rel_perf_floor_eur: float = -1500.0

    # Trailing: sell after price pulls back this % from the recent peak (captures more upside)
    # Trailing: buy after price bounces this % from the recent trough (avoids catching falling knife)
    sell_trail_pct: float = 0.015
    buy_recovery_pct: float = 0.010

    # LLM news via GCP Vertex AI (Gemini). Project/creds from .env: GCP_PROJECT_ID, GCP_CREDENTIALS_JSON.
    gcp_project_id: str | None = None
    gcp_region: str = "us-central1"
    gcp_credentials_path: str | None = None
    llm_news_model: str = "gemini-2.5-flash"
    llm_news_timeout_s: float = 8.0
    llm_min_confidence: float = 0.55
    news_rules_enabled: bool = True
    llm_fallback_enabled: bool = True
    # Cap size for news-driven orders (often smaller than technical max_order_qty).
    news_max_order_qty: int | None = None

    # Stop the bot if relative performance falls below this (damage control).
    rel_perf_stop_bot_eur: float | None = -8000.0

    # Write artifacts/run-{idSimulation}.jsonl when id is known.
    run_log_enabled: bool = True

    # Optional: click "Lancer la simulation" when bot starts on presentation page.
    auto_start_simulation: bool = False

    # Short wait for timeline to populate hidden form fields (0 = skip). Keep low to avoid UI jank.
    sim_ready_wait_s: float = 12.0
    # Reloading Trading when snapshots are empty breaks SimTrade's timeline — keep false.
    reload_on_empty_snap: bool = False
    # Huge form JSON dump at startup — off by default (was freezing Chrome via CDP).
    startup_form_diag: bool = False


def load_config(config_path: str | Path) -> BotConfig:
    p = Path(config_path)
    raw: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    return BotConfig(**raw)


def apply_scenario_overlay(cfg: BotConfig, code_scenario: str | None) -> BotConfig:
    """Merge config/scenarios/{code}.json over base config when present."""
    if not code_scenario:
        return cfg
    overlay_path = Path("config") / "scenarios" / f"{code_scenario}.json"
    if not overlay_path.is_file():
        return cfg
    overlay: dict[str, Any] = json.loads(overlay_path.read_text(encoding="utf-8"))
    merged = {**cfg.model_dump(), **overlay}
    print(
        json.dumps(
            {"scenario_overlay": code_scenario, "keys": sorted(overlay.keys())},
            ensure_ascii=False,
        )
    )
    return BotConfig(**merged)
