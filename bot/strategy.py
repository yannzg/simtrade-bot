from __future__ import annotations

from dataclasses import dataclass

from .page import MarketSnapshot


@dataclass(frozen=True)
class Decision:
    side: str  # "buy" | "sell" | "hold"
    qty: int = 0
    order_type: str = "MAR"
    limit_price: float | None = None
    reason: str = ""


def decide(
    snap: MarketSnapshot,
    *,
    fast_ema_alpha: float,
    slow_ema_alpha: float,
    momentum_threshold: float,
    spread_threshold: float,
    max_order_qty: int,
    max_position_qty: int,
    min_cash_reserve_eur: float,
    stop_loss_pct: float,
    min_prices: int = 8,
    take_profit_pct: float = 0.15,
    entry_price: float | None = None,
    buy_max_price: float = 9.5,
    sell_min_price: float = 10.5,
    sell_trail_pct: float = 0.015,
    buy_recovery_pct: float = 0.010,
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

    # ── Reference price: use mid-price to avoid spread noise ─────────────────
    best_bid = snap.best_bid
    best_ask = snap.best_ask
    ref = last
    if best_bid and best_ask and best_ask > best_bid:
        ref = (best_bid + best_ask) / 2.0

    # ── Emergency stop-loss ───────────────────────────────────────────────────
    if pos > 0 and entry_price is not None and entry_price > 0:
        loss_pct = (entry_price - ref) / entry_price
        if loss_pct >= stop_loss_pct:
            return Decision("sell", qty=pos, order_type="MAR",
                            reason=f"stop-loss {loss_pct:.2%} entry={entry_price:.2f}")

    # ── Capacity ──────────────────────────────────────────────────────────────
    max_affordable = int(max(0.0, cash - min_cash_reserve_eur) // last)
    buy_capacity = max(0, min(max_affordable, max_position_qty - pos))
    sell_capacity = pos

    # ── Recent price window (peak and trough detection) ───────────────────────
    window = prices[:min(len(prices), 20)]
    p_min = min(window)   # recent trough
    p_max = max(window)   # recent peak

    # ── SELL logic: trailing sell above sell_min_price ────────────────────────
    # Conditions:
    #   1. Price is above sell_min_price (we're in the "sell zone")
    #   2. Recent peak was also above sell_min_price (confirmed we reached a real high)
    #   3. Price has pulled back sell_trail_pct% from that peak (peak is in, don't sell early)
    #      OR price is still AT the peak (in case peak = current price, we wait for pullback)
    #
    # Example: peak=11.2, trail=1.5% → sell trigger at 11.2 × (1-0.015) = 11.03
    # If price goes 10.5→11→11.2 (peak)→11.05→sell at 11.03 ✓
    # If price goes 10.5→10.6 (peak)→hold because 10.6×0.985=10.44 < sell_min_price
    if sell_capacity > 0 and last > sell_min_price and p_max > sell_min_price:
        trail_trigger = p_max * (1.0 - sell_trail_pct)
        pullback_enough = last <= trail_trigger
        if pullback_enough:
            qty = min(max_order_qty, sell_capacity)
            return Decision(
                "sell", qty=qty, order_type="MAR",
                reason=f"SELL-TRAIL peak={p_max:.2f} trigger={trail_trigger:.2f} last={last:.2f}",
            )

    # ── BUY logic: confirmed bounce below buy_max_price ───────────────────────
    # Conditions:
    #   1. Price is below buy_max_price (we're in the "buy zone")
    #   2. Recent trough was also below buy_max_price (confirmed we hit a real low)
    #   3. Price has bounced buy_recovery_pct% above that trough (bottom confirmed, not falling knife)
    #
    # Example: trough=8.5, recovery=1% → buy trigger at 8.5 × 1.01 = 8.585
    # If price goes 9.5→8.8→8.5 (trough)→8.56→buy at 8.585 ✓
    # If price is 9.4 and falling (trough=9.4) → buy trigger=9.494, hold until bounce confirmed
    if buy_capacity > 0 and last < buy_max_price and p_min < buy_max_price:
        recovery_trigger = p_min * (1.0 + buy_recovery_pct)
        bounced_enough = last >= recovery_trigger
        if bounced_enough:
            qty = min(max_order_qty, buy_capacity)
            return Decision(
                "buy", qty=qty, order_type="MAR",
                reason=f"BUY-BOUNCE trough={p_min:.2f} trigger={recovery_trigger:.2f} last={last:.2f}",
            )

    return Decision(
        "hold",
        reason=(
            f"last={last:.2f} | "
            f"buy: need <{buy_max_price} bounce from {p_min:.2f} (>{p_min*(1+buy_recovery_pct):.2f}) | "
            f"sell: need >{sell_min_price} pullback from {p_max:.2f} (<{p_max*(1-sell_trail_pct):.2f})"
        ),
    )
