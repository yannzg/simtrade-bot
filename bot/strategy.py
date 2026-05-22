from __future__ import annotations

"""
Technical layer (range / EMA / trailing).

Priority in run.py: news rules + LLM override technical signals when fresh headlines
match; technical fills quiet periods and harvests swings without fighting news sells.
Relative-perf guards (session.apply_rel_perf_guard) apply after both layers merge.
"""

import statistics
from dataclasses import dataclass

from .page import MarketSnapshot


@dataclass(frozen=True)
class Decision:
    side: str  # "buy" | "sell" | "hold"
    qty: int = 0
    order_type: str = "MAR"
    trigger_price: float | None = None  # "Seuil" for ASD/APD (stop)
    limit_price: float | None = None
    reason: str = ""


def spike_guard_blocks_buy(
    *,
    best_ask: float | None,
    last: float,
    order_type: str,
    limit_price: float | None,
    spike_pct: float = 0.015,
) -> bool:
    """
    Block market-style buys when the ask has dislocated above last.

    LIM at last (wide-spread strategy) is allowed: limit sits below the ask spike.
    """
    if not best_ask or last <= 0 or best_ask <= last * (1.0 + spike_pct):
        return False
    ot = order_type.upper()
    if ot in ("MAR", "ML"):
        return True
    if ot == "LIM" and limit_price is not None:
        # Passive limit at/below last — not chasing the inflated ask.
        if limit_price <= last * 1.002:
            return False
        return limit_price >= best_ask
    return False


def decide(
    snap: MarketSnapshot,
    *,
    fast_ema_alpha: float,
    slow_ema_alpha: float,
    momentum_threshold: float,
    spread_threshold: float,
    allowed_order_types: list[str] | None = None,
    target_position_qty: int | None = None,
    position_band_qty: int = 0,
    max_order_qty: int,
    max_position_qty: int,
    min_cash_reserve_eur: float,
    stop_loss_pct: float,
    min_prices: int = 6,
    take_profit_pct: float = 0.15,
    entry_price: float | None = None,
    buy_max_price: float = 10.3,    # hard safety guard only (won't buy above this)
    sell_min_price: float = 8.0,    # hard safety guard only (won't sell below this)
    sell_trail_pct: float = 0.015,
    buy_recovery_pct: float = 0.003,
) -> Decision:
    cash = snap.cash_eur
    pos = snap.titles_qty

    if cash is None or pos is None:
        return Decision("hold", reason="missing cash/position")

    prices = snap.recent_prices
    last = snap.last_price or (prices[0] if prices else None)
    if last is None or last <= 0:
        return Decision("hold", reason="missing price")

    if len(prices) < min_prices:
        return Decision("hold", reason=f"need {min_prices} prices, have {len(prices)}")

    # Filter spike outliers for EMA only — extreme session prices are valid range anchors.
    # A single ask-price fill at 138€ while last=133€ should not skew the EMA,
    # but IS a real historical high and should stay in the range array.
    prices_ema = prices
    if len(prices) >= 4:
        med = statistics.median(prices)
        clean = [p for p in prices if abs(p - med) / med <= 0.03]
        if len(clean) >= min_prices:
            prices_ema = clean

    # ── Reference price ───────────────────────────────────────────────────────
    best_bid = snap.best_bid
    best_ask = snap.best_ask
    ref = last
    rel_spread = None
    if best_bid and best_ask and best_ask > best_bid:
        ref = (best_bid + best_ask) / 2.0
        if ref > 0:
            rel_spread = (best_ask - best_bid) / ref

    allowed = [s.upper() for s in (allowed_order_types or ["ML", "LIM", "MAR"])]
    allowed = [s for s in allowed if s in {"MAR", "LIM", "ML", "ASD", "APD"}]
    if not allowed:
        allowed = ["MAR"]

    def _pick_order_type(side: str) -> tuple[str, float | None]:
        """
        Choose order type based on spread width, session position, and side.

        BUY:
          wide spread  → LIM at last: avoid paying the full ask premium; fill at last trade.
          narrow spread → ML: fill immediately at best ask with no book sweep.
          no data       → LIM at last (conservative fallback).

        SELL:
          deep in session high zone (price_pct ≥ 0.75)
              → ML regardless of spread: grab best bid now before reversal.
          wide spread  → LIM at best_bid: sell at the current best bid, avoid sweep below.
          narrow spread → ML: clean exit at best bid, no sweep.
          no data       → ML (fast exit is preferable for sells).
        """
        side_u = side.lower()

        if side_u == "buy":
            if rel_spread is not None:
                if rel_spread > spread_threshold:
                    # Wide spread: fill at the last transaction price rather than the ask.
                    if "LIM" in allowed:
                        return "LIM", float(last)
                else:
                    # Narrow spread: ML takes the best ask immediately without sweeping.
                    if "ML" in allowed:
                        return "ML", None
            # No spread data — conservative fallback.
            if "LIM" in allowed:
                return "LIM", float(last)
            if "ML" in allowed:
                return "ML", None
            return "MAR", None

        if side_u == "sell":
            if rel_spread is not None:
                if rel_spread > spread_threshold:
                    # Near session peak: don't risk an unfilled limit while price reverses.
                    if price_pct >= 0.75 and "ML" in allowed:
                        return "ML", None
                    # Moderate session position: limit at bid guarantees the best bid price.
                    if "LIM" in allowed and best_bid:
                        return "LIM", float(best_bid)
                else:
                    # Narrow spread: ML fills cleanly at current best bid.
                    if "ML" in allowed:
                        return "ML", None
            # No spread data — ML for fast exit.
            if "ML" in allowed:
                return "ML", None
            if "MAR" in allowed:
                return "MAR", None
            if "LIM" in allowed and best_bid:
                return "LIM", float(best_bid)

        if "ML" in allowed:
            return "ML", None
        if "MAR" in allowed:
            return "MAR", None
        return allowed[0], None

    # ── EMA momentum ─────────────────────────────────────────────────────────
    def _ema(plist: list[float], alpha: float) -> float:
        e = plist[-1]
        for p in plist[-2::-1]:
            e = alpha * p + (1 - alpha) * e
        return e

    fast_ema = _ema(prices_ema, fast_ema_alpha)
    slow_ema = _ema(prices_ema, slow_ema_alpha)
    momentum = (fast_ema - slow_ema) / slow_ema if slow_ema > 0 else 0.0

    # ── Capacity ──────────────────────────────────────────────────────────────
    max_affordable = int(max(0.0, cash - min_cash_reserve_eur) // last)
    buy_capacity = max(0, min(max_affordable, max_position_qty - pos))
    sell_capacity = pos

    # Relative-performance overlay: trade around a target (baseline) position.
    # If target_position_qty is provided, we bias decisions so we don't drift far
    # from that exposure; this tends to improve "relative performance" vs do-nothing.
    band = max(0, int(position_band_qty))
    tgt = int(target_position_qty) if target_position_qty is not None else None
    if tgt is not None:
        # Hard caps for overlay. Still respect absolute max_position_qty.
        overlay_min = max(0, tgt - band)
        overlay_max = min(max_position_qty, tgt + band)
        buy_capacity = max(0, min(buy_capacity, overlay_max - pos))
        sell_capacity = max(0, min(sell_capacity, pos - overlay_min))
        # Already long vs baseline: let news drive adds; block discretionary dip-buys.
        if pos > overlay_max:
            buy_capacity = 0

    # ── Rolling windows ───────────────────────────────────────────────────────
    # Session window: full rolling history (up to 300 prices / 90 s injected by run.py).
    # "Where are we in today's price journey?" — prevents treating a mid-session
    # dip as a trough when the stock has actually been falling all session.
    # Local window: 20 most recent prices — fine-grained peak/trough for trigger mechanics.
    session_w = prices                        # index 0 = most recent
    local_w   = prices[:min(len(prices), 20)]

    p_min, p_max = min(session_w), max(session_w)  # session range
    l_min, l_max = min(local_w),   max(local_w)    # local peak / trough

    p_range = p_max - p_min

    if p_range < 0.05:
        return Decision("hold", reason=f"range too tight ({p_range:.2f}), waiting for move")

    price_pct = (last - p_min) / p_range  # 0 = at session low, 1 = at session high
    meta = f"pct={price_pct:.2f} [{p_min:.2f}-{p_max:.2f}] local=[{l_min:.2f}-{l_max:.2f}] last={last:.2f}"

    # ── SELL: trailing from the LOCAL peak while in session HIGH zone ─────────
    # At session top (price_pct high), allow exit on a small local pullback even if
    # EMA is still positive — otherwise pct≈1.00 blocks sells until momentum flips.
    sell_floor = max(sell_min_price, entry_price) if entry_price else sell_min_price
    if sell_capacity > 0 and last > sell_floor:
        trail_trigger = l_max * (1.0 - sell_trail_pct)
        at_session_top = price_pct >= 0.92
        # Near local peak: softer pullback threshold when already at session high.
        soft_trigger = l_max * (1.0 - sell_trail_pct * 0.4) if at_session_top else trail_trigger
        pullback = last <= trail_trigger or (at_session_top and last <= soft_trigger)
        in_high_zone = price_pct >= 0.60
        ema_topping = momentum < momentum_threshold
        session_top_exit = at_session_top and pullback and in_high_zone
        if in_high_zone and pullback and (ema_topping or session_top_exit):
            qty = min(sell_capacity, max_order_qty)
            ot, lim = _pick_order_type("sell")
            return Decision(
                "sell",
                qty=qty,
                order_type=ot,
                limit_price=lim,
                reason=f"SELL-TRAIL peak={p_max:.2f} trig={trail_trigger:.2f} mom={momentum:.4f} {meta}")

    # ── BUY: confirmed bounce from LOCAL trough while in session LOW zone ─────
    if buy_capacity > 0 and last < buy_max_price:
        recovery_trigger = l_min * (1.0 + buy_recovery_pct)
        at_trough = last >= recovery_trigger and price_pct <= 0.25
        ema_bottoming = momentum > 0  # require confirmed EMA crossover, not just "not falling"
        if at_trough and ema_bottoming:
            qty = min(buy_capacity, max_order_qty)
            ot, lim = _pick_order_type("buy")
            if spike_guard_blocks_buy(
                best_ask=best_ask, last=last, order_type=ot, limit_price=lim
            ):
                return Decision(
                    "hold",
                    reason=f"spike-guard: ask={best_ask:.2f} >> last={last:.2f} type={ot}",
                )
            return Decision(
                "buy",
                qty=qty,
                order_type=ot,
                limit_price=lim,
                reason=f"BUY-BOUNCE trough={p_min:.2f} trig={recovery_trigger:.2f} mom={momentum:.4f} {meta}")

    return Decision("hold", reason=meta)
