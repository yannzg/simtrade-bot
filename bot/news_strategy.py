from __future__ import annotations

import asyncio
import json
import re

from .intro_parse import IntroHints
from .news_llm import (
    build_llm_prompt,
    ensure_genai_client,
    gemini_classify,
    parse_action_json,
)
from .news_rules import RuleResult, is_informational_headline, match_news_rules
from .page import MarketSnapshot
from .strategy import Decision

_cache: dict[str, tuple[str, str, float]] = {}


def _qty_decision(
    action: str,
    reason: str,
    *,
    snap: MarketSnapshot,
    max_order_qty: int,
    max_position_qty: int,
    min_cash_reserve_eur: float,
    prefix: str,
    last: float,
) -> Decision:
    pos = int(snap.titles_qty or 0)
    cash = float(snap.cash_eur or 0)
    short = f"{prefix}: {reason[:90]}"

    if action == "buy":
        if cash <= min_cash_reserve_eur:
            return Decision("hold", reason=f"{prefix}: insufficient cash")
        affordable = int(max(0.0, cash - min_cash_reserve_eur) // last)
        cap = max(0, max_position_qty - pos)
        qty = max(0, min(affordable, cap, max_order_qty))
        if qty > 0:
            return Decision("buy", qty=qty, order_type="LIM", limit_price=last, reason=short)
    elif action == "sell":
        qty = max(0, min(pos, max_order_qty))
        if qty > 0:
            return Decision("sell", qty=qty, order_type="ML", reason=short)

    return Decision("hold", reason=short)


def _apply_rule_result(rule: RuleResult, snap: MarketSnapshot, **kwargs) -> Decision:
    return _qty_decision(
        rule.action,
        rule.reason,
        snap=snap,
        prefix=f"news(rule:{rule.rule_id})",
        last=float(snap.last_price or 0),
        **kwargs,
    )


async def decide_from_news(
    headline: str,
    snap: MarketSnapshot,
    *,
    max_order_qty: int,
    max_position_qty: int,
    min_cash_reserve_eur: float,
    sim_context: str = "",
    code_scenario: str | None = None,
    intro_hints: IntroHints | None = None,
    news_rules_enabled: bool = True,
    llm_fallback_enabled: bool = True,
    llm_min_confidence: float = 0.55,
    gcp_project_id: str | None = None,
    gcp_region: str = "us-central1",
    gcp_credentials_path: str | None = None,
    model: str = "gemini-2.5-flash",
    llm_timeout_s: float = 8.0,
    rel_perf_eur: float | None = None,
) -> Decision:
    line = re.sub(r"\s+", " ", (headline or "").strip())
    if not line:
        return Decision("hold", reason="news: empty")

    last = float(snap.last_price or 0)
    if last <= 0:
        return Decision("hold", reason="news: no price")

    hints = intro_hints or IntroHints()
    qty_kw = dict(
        snap=snap,
        max_order_qty=max_order_qty,
        max_position_qty=max_position_qty,
        min_cash_reserve_eur=min_cash_reserve_eur,
    )

    if news_rules_enabled:
        rule = match_news_rules(line, code_scenario=code_scenario, hints=hints)
        if rule is not None:
            print(
                json.dumps(
                    {
                        "news_rule": rule.action,
                        "rule_id": rule.rule_id,
                        "confidence": rule.confidence,
                        "reason": rule.reason[:120],
                        "headline": line[:80],
                    },
                    ensure_ascii=False,
                )
            )
            return _apply_rule_result(rule, **qty_kw)

    if is_informational_headline(line):
        return Decision("hold", reason="news: informational")

    if not llm_fallback_enabled:
        return Decision("hold", reason="news: no rule match, LLM disabled")

    if line in _cache:
        action, reason, confidence = _cache[line]
        if confidence < llm_min_confidence:
            return Decision(
                "hold",
                reason=f"news(vertex): low confidence {confidence:.2f}",
            )
        return _qty_decision(
            action, reason, prefix="news(vertex)", last=last, **qty_kw
        )

    if not ensure_genai_client(
        gcp_project_id=gcp_project_id,
        gcp_region=gcp_region,
        gcp_credentials_path=gcp_credentials_path,
    ):
        return Decision("hold", reason="news: vertex not configured")

    prompt = build_llm_prompt(
        line,
        last=last,
        titles_qty=int(snap.titles_qty or 0),
        cash_eur=float(snap.cash_eur or 0),
        sim_context=sim_context,
        intro_hints=hints,
        rel_perf_eur=rel_perf_eur,
    )
    try:
        raw = await gemini_classify(
            prompt,
            model,
            llm_timeout_s,
            gcp_project_id=gcp_project_id,
            gcp_region=gcp_region,
            gcp_credentials_path=gcp_credentials_path,
        )
        action, reason, confidence = parse_action_json(raw)
        _cache[line] = (action, reason, confidence)
        print(
            json.dumps(
                {
                    "news_llm": action,
                    "confidence": round(confidence, 3),
                    "llm_min_confidence": llm_min_confidence,
                    "reason": reason,
                    "headline": line[:80],
                    "model": model,
                },
                ensure_ascii=False,
            )
        )
        if confidence < llm_min_confidence:
            return Decision(
                "hold",
                reason=f"news(vertex): low confidence {confidence:.2f}",
            )
    except asyncio.TimeoutError:
        print(json.dumps({"news_llm_error": "timeout", "headline": line[:60]}, ensure_ascii=False))
        return Decision("hold", reason="news(llm): timeout")
    except Exception as exc:
        print(json.dumps({"news_llm_error": str(exc), "headline": line[:60]}, ensure_ascii=False))
        return Decision("hold", reason="news(llm): error")

    return _qty_decision(action, reason, prefix="news(vertex)", last=last, **qty_kw)


async def decide_from_news_batch(
    headlines: list[str],
    snap: MarketSnapshot,
    *,
    max_order_qty: int,
    max_position_qty: int,
    min_cash_reserve_eur: float,
    sim_context: str = "",
    code_scenario: str | None = None,
    intro_hints: IntroHints | None = None,
    news_rules_enabled: bool = True,
    llm_fallback_enabled: bool = True,
    llm_min_confidence: float = 0.55,
    gcp_project_id: str | None = None,
    gcp_region: str = "us-central1",
    gcp_credentials_path: str | None = None,
    model: str = "gemini-2.5-flash",
    llm_timeout_s: float = 8.0,
    rel_perf_eur: float | None = None,
) -> Decision:
    decision, _headline = await decide_from_news_batch_with_source(
        headlines,
        snap,
        max_order_qty=max_order_qty,
        max_position_qty=max_position_qty,
        min_cash_reserve_eur=min_cash_reserve_eur,
        sim_context=sim_context,
        code_scenario=code_scenario,
        intro_hints=intro_hints,
        news_rules_enabled=news_rules_enabled,
        llm_fallback_enabled=llm_fallback_enabled,
        llm_min_confidence=llm_min_confidence,
        gcp_project_id=gcp_project_id,
        gcp_region=gcp_region,
        gcp_credentials_path=gcp_credentials_path,
        model=model,
        llm_timeout_s=llm_timeout_s,
        rel_perf_eur=rel_perf_eur,
    )
    return decision


async def decide_from_news_batch_with_source(
    headlines: list[str],
    snap: MarketSnapshot,
    *,
    max_order_qty: int,
    max_position_qty: int,
    min_cash_reserve_eur: float,
    sim_context: str = "",
    code_scenario: str | None = None,
    intro_hints: IntroHints | None = None,
    news_rules_enabled: bool = True,
    llm_fallback_enabled: bool = True,
    llm_min_confidence: float = 0.55,
    gcp_project_id: str | None = None,
    gcp_region: str = "us-central1",
    gcp_credentials_path: str | None = None,
    model: str = "gemini-2.5-flash",
    llm_timeout_s: float = 8.0,
    rel_perf_eur: float | None = None,
) -> tuple[Decision, str | None]:
    decisions = []
    for h in headlines:
        d = await decide_from_news(
            h,
            snap,
            max_order_qty=max_order_qty,
            max_position_qty=max_position_qty,
            min_cash_reserve_eur=min_cash_reserve_eur,
            sim_context=sim_context,
            code_scenario=code_scenario,
            intro_hints=intro_hints,
            news_rules_enabled=news_rules_enabled,
            llm_fallback_enabled=llm_fallback_enabled,
            llm_min_confidence=llm_min_confidence,
            gcp_project_id=gcp_project_id,
            gcp_region=gcp_region,
            gcp_credentials_path=gcp_credentials_path,
            model=model,
            llm_timeout_s=llm_timeout_s,
            rel_perf_eur=rel_perf_eur,
        )
        decisions.append((d, h))

    sells = [(d, h) for d, h in decisions if d.side == "sell" and d.qty > 0]
    buys = [(d, h) for d, h in decisions if d.side == "buy" and d.qty > 0]
    if sells:
        return sells[0]
    if buys:
        return buys[0]
    return Decision("hold", reason="news: no actionable signal"), None
