from __future__ import annotations

import asyncio
import json
import os
import re

import anthropic

from .page import MarketSnapshot
from .strategy import Decision

# Headlines that are structurally non-actionable regardless of content.
_INFO_ONLY = (
    "début de la simulation",
    "ouverture du marché",
    "note technique",
    "lire la note",
    "rappel :",
    "rappel du consensus",
    "ag aujourd",
    "fermeture du marché",
    "fermeture du marche",
    "femeture",
    "fin de la simulation",
)

# Per-session cache: headline text → (action, reason)
_cache: dict[str, tuple[str, str]] = {}
_client: anthropic.AsyncAnthropic | None = None


def _get_client(api_key: str | None) -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        _client = anthropic.AsyncAnthropic(api_key=key)
    return _client


async def decide_from_news(
    headline: str,
    snap: MarketSnapshot,
    *,
    max_order_qty: int,
    max_position_qty: int,
    min_cash_reserve_eur: float,
    sim_context: str = "",
    api_key: str | None = None,
    model: str = "claude-haiku-4-5-20251001",
) -> Decision:
    line = re.sub(r"\s+", " ", (headline or "").strip())
    low = line.lower()
    if not line:
        return Decision("hold", reason="news: empty")

    for pat in _INFO_ONLY:
        if pat in low:
            return Decision("hold", reason=f"news: informational")

    pos = int(snap.titles_qty or 0)
    cash = float(snap.cash_eur or 0)
    last = float(snap.last_price or 0)
    if last <= 0:
        return Decision("hold", reason="news: no price")

    def _buy_qty() -> int:
        if cash <= min_cash_reserve_eur:
            return 0
        affordable = int(max(0.0, cash - min_cash_reserve_eur) // last)
        cap = max(0, max_position_qty - pos)
        return max(0, min(affordable, cap, max_order_qty))

    def _sell_qty() -> int:
        return max(0, min(pos, max_order_qty))

    if line not in _cache:
        client = _get_client(api_key)
        ctx = f"\nSimulation context: {sim_context}" if sim_context else ""
        prompt = (
            f"You are a quantitative trader in a stock market simulation.{ctx}\n"
            f"Current stock price: {last:.2f}€ | Position: {pos} shares | Cash: {cash:.2f}€\n\n"
            f'News headline: "{line}"\n\n'
            "Should a trader buy, sell, or hold based on this headline?\n"
            "- buy: clearly bullish — news that should push the stock price up\n"
            "- sell: clearly bearish — news that should push the stock price down\n"
            "- hold: neutral, ambiguous, informational, or no direct price impact\n\n"
            'Reply with JSON only: {"action": "buy"|"sell"|"hold", "reason": "one sentence"}'
        )
        try:
            resp = await client.messages.create(
                model=model,
                max_tokens=120,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", resp.content[0].text.strip())
            data = json.loads(raw)
            action = str(data.get("action", "hold")).lower().strip()
            reason = str(data.get("reason", ""))
            if action not in ("buy", "sell", "hold"):
                action = "hold"
            _cache[line] = (action, reason)
            print(json.dumps({"news_llm": action, "reason": reason, "headline": line[:80]}, ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({"news_llm_error": str(exc), "headline": line[:60]}, ensure_ascii=False))
            return Decision("hold", reason="news(llm): error")

    action, reason = _cache[line]
    short_reason = f"news(llm): {reason[:90]}"

    if action == "buy":
        qty = _buy_qty()
        if qty > 0:
            return Decision("buy", qty=qty, order_type="MAR", reason=short_reason)
    elif action == "sell":
        qty = _sell_qty()
        if qty > 0:
            return Decision("sell", qty=qty, order_type="MAR", reason=short_reason)

    return Decision("hold", reason=short_reason)


async def decide_from_news_batch(
    headlines: list[str],
    snap: MarketSnapshot,
    *,
    max_order_qty: int,
    max_position_qty: int,
    min_cash_reserve_eur: float,
    sim_context: str = "",
    api_key: str | None = None,
    model: str = "claude-haiku-4-5-20251001",
) -> Decision:
    """Evaluate all new headlines concurrently and return the highest-priority action."""
    decisions = await asyncio.gather(*[
        decide_from_news(
            h, snap,
            max_order_qty=max_order_qty,
            max_position_qty=max_position_qty,
            min_cash_reserve_eur=min_cash_reserve_eur,
            sim_context=sim_context,
            api_key=api_key,
            model=model,
        )
        for h in headlines
    ])

    sells = [d for d in decisions if d.side == "sell" and d.qty > 0]
    buys  = [d for d in decisions if d.side == "buy"  and d.qty > 0]

    # Sells take priority (bad news tends to move faster)
    if sells:
        return sells[0]
    if buys:
        return buys[0]
    return Decision("hold", reason="news(llm): no actionable signal")
