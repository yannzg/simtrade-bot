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


def _ema(prices: list[float], alpha: float) -> float | None:
    if not prices:
        return None
    val = prices[-1]
    for p in reversed(prices[:-1]):
        val = alpha * p + (1.0 - alpha) * val
    return val


def _efficiency_ratio(prices: list[float], window: int) -> float:
    """1.0 = perfect trend, 0.0 = pure oscillation."""
    seq = prices[:window]
    if len(seq) < 3:
        return 0.5
    net = abs(seq[0] - seq[-1])
    total = sum(abs(seq[i] - seq[i + 1]) for i in range(len(seq) - 1))
    return net / total if total > 0 else 0.0


def _rolling_volatility(prices: list[float], window: int) -> float | None:
    seq = prices[:window]
    if len(seq) < 3:
        return None
    returns = [
        (seq[i] - seq[i + 1]) / seq[i + 1]
        for i in range(len(seq) - 1)
        if seq[i + 1] != 0
    ]
    if len(returns) < 2:
        return None
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / len(returns)
    return variance ** 0.5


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
    min_prices: int = 4,
    take_profit_pct: float = 0.04,
    entry_price: float | None = None,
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

    # ── Hard exits ────────────────────────────────────────────────
    # Use mid-price as reference to avoid false triggers from bid-ask spread noise.
    best_bid = snap.best_bid
    best_ask = snap.best_ask
    ref_price = last
    if best_bid and best_ask and best_ask > best_bid:
        ref_price = (best_bid + best_ask) / 2.0

    if pos > 0 and entry_price is not None and entry_price > 0:
        loss_pct = (entry_price - ref_price) / entry_price
        if loss_pct >= stop_loss_pct:
            return Decision("sell", qty=pos, order_type="MAR",
                            reason=f"stop-loss {loss_pct:.2%} ref={ref_price:.2f} entry={entry_price:.2f}")

    if pos > 0 and entry_price is not None and entry_price > 0:
        gain_pct = (ref_price - entry_price) / entry_price
        if gain_pct >= take_profit_pct:
            return Decision("sell", qty=pos, order_type="MAR",
                            reason=f"take-profit {gain_pct:.2%} ref={ref_price:.2f} entry={entry_price:.2f}")

    # ── Market data ───────────────────────────────────────────────
    spread_position: float | None = None
    rel_spread: float | None = None

    if best_bid and best_ask and best_ask > best_bid and best_bid > 0:
        spread_range = best_ask - best_bid
        mid = (best_bid + best_ask) / 2.0
        rel_spread = spread_range / mid
        spread_position = min(1.0, max(0.0, (last - best_bid) / spread_range))

    # ── Capacity ──────────────────────────────────────────────────
    max_affordable = int(max(0.0, cash - min_cash_reserve_eur) // last)
    buy_capacity = max(0, min(max_affordable, max_position_qty - pos))
    sell_capacity = pos

    # ── Strategy 1: spread-capture with LIM orders ───────────────
    # Simulated traders use market orders that hit our resting LIM orders.
    # Liquidity traders act regardless of price → our bids/asks WILL fill.
    # Place LIM buy at bid (slightly above to jump queue), LIM sell at ask.
    if best_bid is not None and best_ask is not None:
        use_lim = rel_spread is not None and rel_spread >= spread_threshold

        # Buy if we have capacity — prefer spread_position near bid, but
        # if we have no position at all, place LIM buy anyway (be in the queue).
        if buy_capacity > 0:
            # Aggressive if spread_position low (near bid) or no position at all
            want_buy = (spread_position is not None and spread_position <= 0.40) or (pos == 0)
            if want_buy:
                qty = min(max_order_qty, buy_capacity)
                if use_lim:
                    lim = round(best_bid * 1.002, 2)
                    return Decision("buy", qty=qty, order_type="LIM", limit_price=lim,
                                    reason=f"spread-buy sp={spread_position and round(spread_position,2)} bid={best_bid} lim={lim:.2f}")
                else:
                    return Decision("buy", qty=qty, order_type="MAR",
                                    reason=f"spread-buy MAR sp={spread_position and round(spread_position,2)}")

        # Sell if we have a position — prefer spread_position near ask,
        # but also sell if we've been holding and price is at or above mid.
        if sell_capacity > 0:
            want_sell = (spread_position is not None and spread_position >= 0.60) or (
                spread_position is None and pos > 0
            )
            if want_sell:
                qty = min(max_order_qty, sell_capacity)
                if use_lim:
                    lim = round(best_ask * 0.998, 2)
                    return Decision("sell", qty=qty, order_type="LIM", limit_price=lim,
                                    reason=f"spread-sell sp={spread_position and round(spread_position,2)} ask={best_ask} lim={lim:.2f}")
                else:
                    return Decision("sell", qty=qty, order_type="MAR",
                                    reason=f"spread-sell MAR sp={spread_position and round(spread_position,2)}")

    # ── Strategy 2: EMA crossover fallback (no bid/ask data) ─────
    er = _efficiency_ratio(prices, min(len(prices), 10))
    vol = _rolling_volatility(prices, min(len(prices), 10))

    fast_ema = _ema(prices, fast_ema_alpha)
    slow_ema = _ema(prices, slow_ema_alpha) if len(prices) >= 4 else None

    ema_signal = 0.0
    if fast_ema and slow_ema and slow_ema > 0:
        ema_signal = (fast_ema - slow_ema) / slow_ema

    er_multiplier = max(1.0, 3.0 * (1.0 - er))
    vol_multiplier = max(1.0, (vol or 0) / max(momentum_threshold, 1e-9) * 0.4)
    effective_threshold = momentum_threshold * max(er_multiplier, vol_multiplier)

    meta = f"er={er:.2f} sp={spread_position and round(spread_position,2)} sig={ema_signal:.4f} thr={effective_threshold:.4f}"

    def _sized_qty(capacity: int) -> int:
        if capacity <= 0:
            return 0
        strength = min(1.0, abs(ema_signal) / max(effective_threshold * 3.0, 1e-9))
        return min(max(1, int(max_order_qty * max(0.3, strength))), capacity)

    if ema_signal >= effective_threshold:
        qty = _sized_qty(buy_capacity)
        if qty <= 0:
            return Decision("hold", reason=f"ema-buy but no capacity — {meta}")
        return Decision("buy", qty=qty, order_type="MAR", reason=f"ema-buy {meta}")

    if ema_signal <= -effective_threshold:
        qty = _sized_qty(sell_capacity)
        if qty <= 0:
            return Decision("hold", reason=f"ema-sell but no position — {meta}")
        return Decision("sell", qty=qty, order_type="MAR", reason=f"ema-sell {meta}")

    return Decision("hold", reason=meta)
