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
    protective_orders_enabled: bool = True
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
    min_trade_interval_s: float = 15.0

    # Number of consecutive polls the signal must stay above threshold before acting
    signal_persistence: int = 3

    # Minimum number of recent prices required before the strategy acts
    min_prices: int = 8

    # Hard price thresholds: only buy below this, only sell above this
    buy_max_price: float = 9.5
    sell_min_price: float = 10.5

    # Trailing: sell after price pulls back this % from the recent peak (captures more upside)
    # Trailing: buy after price bounces this % from the recent trough (avoids catching falling knife)
    sell_trail_pct: float = 0.015
    buy_recovery_pct: float = 0.010


def load_config(config_path: str | Path) -> BotConfig:
    p = Path(config_path)
    raw: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    return BotConfig(**raw)
