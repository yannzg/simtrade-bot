from __future__ import annotations

import asyncio
import json
import re

from .gcp_env import (
    log_vertex_config_missing_once,
    resolve_credentials_path,
    resolve_gcp_project_id,
    resolve_gcp_region,
)
from .intro_parse import IntroHints
from .news_rules import RuleResult, is_informational_headline, match_news_rules
from .page import MarketSnapshot
from .strategy import Decision

_cache: dict[str, tuple[str, str]] = {}
_vertex_ready = False
_vertex_init_error: str | None = None
_config_warned = False


def _ensure_vertex(
    *,
    gcp_project_id: str | None,
    gcp_region: str,
    gcp_credentials_path: str | None,
) -> bool:
    global _vertex_ready, _vertex_init_error, _config_warned
    if _vertex_ready:
        return True
    if _vertex_init_error:
        return False

    project = resolve_gcp_project_id(gcp_project_id)
    region = resolve_gcp_region(gcp_region)
    creds_path = resolve_credentials_path(gcp_credentials_path)

    if not project or not creds_path:
        if not _config_warned:
            log_vertex_config_missing_once()
            _config_warned = True
        _vertex_init_error = "missing project or credentials"
        return False

    try:
        from google.oauth2 import service_account
        import vertexai

        credentials = service_account.Credentials.from_service_account_file(
            creds_path,
            scopes=["https://www.googleapis.com/auth/cloud-platform"],
        )
        vertexai.init(project=project, location=region, credentials=credentials)
        _vertex_ready = True
        print(
            json.dumps(
                {
                    "news_llm_provider": "vertex_gemini",
                    "gcp_project": project,
                    "gcp_region": region,
                },
                ensure_ascii=False,
            )
        )
        return True
    except Exception as exc:
        _vertex_init_error = str(exc)
        print(json.dumps({"news_llm_init_error": str(exc)}, ensure_ascii=False))
        return False


async def _gemini_classify(prompt: str, model: str, timeout_s: float) -> str:
    from vertexai.generative_models import GenerativeModel

    gen_model = GenerativeModel(model)

    def _call() -> str:
        response = gen_model.generate_content(
            prompt,
            generation_config={"max_output_tokens": 512, "temperature": 0.1},
        )
        text = getattr(response, "text", None) or ""
        if not text and getattr(response, "candidates", None):
            parts = response.candidates[0].content.parts
            text = "".join(getattr(p, "text", "") for p in parts)
        return text.strip()

    return await asyncio.wait_for(asyncio.to_thread(_call), timeout=timeout_s)


def _parse_action_json(raw: str) -> tuple[str, str, float]:
    cleaned = re.sub(r"```(?:json)?", "", raw, flags=re.IGNORECASE).strip().strip("`")
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{[^{}]*\}", cleaned, re.DOTALL)
        if match:
            data = json.loads(match.group(0))
        else:
            action_m = re.search(r'"action"\s*:\s*"(buy|sell|hold)"', cleaned, re.I)
            if not action_m:
                raise
            reason_m = re.search(r'"reason"\s*:\s*"([^"]*)"', cleaned)
            conf_m = re.search(r'"confidence"\s*:\s*([\d.]+)', cleaned)
            conf = float(conf_m.group(1)) if conf_m else 0.7
            return action_m.group(1).lower(), reason_m.group(1) if reason_m else "", conf
    action = str(data.get("action", "hold")).lower().strip()
    reason = str(data.get("reason", ""))
    try:
        confidence = float(data.get("confidence", 0.7))
    except (TypeError, ValueError):
        confidence = 0.7
    if action not in ("buy", "sell", "hold"):
        action = "hold"
    return action, reason, confidence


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
        action, reason = _cache[line][0], _cache[line][1]
        return _qty_decision(
            action, reason, prefix="news(vertex)", last=last, **qty_kw
        )

    if not _ensure_vertex(
        gcp_project_id=gcp_project_id,
        gcp_region=gcp_region,
        gcp_credentials_path=gcp_credentials_path,
    ):
        return Decision("hold", reason="news: vertex not configured")

    ctx = f"\n{sim_context}" if sim_context else ""
    prompt = (
        f"You are a quantitative trader in a stock market simulation.{ctx}\n"
        f"Current stock price: {last:.2f}€ | Position: {int(snap.titles_qty or 0)} shares | "
        f"Cash: {float(snap.cash_eur or 0):.2f}€\n\n"
        f'News headline: "{line}"\n\n'
        "Should a trader buy, sell, or hold based on this headline?\n"
        "- buy: clearly bullish\n- sell: clearly bearish\n- hold: neutral or unclear\n\n"
        'Output one JSON object only: {"action":"buy"|"sell"|"hold","reason":"one sentence","confidence":0.0-1.0}'
    )
    try:
        raw = await _gemini_classify(prompt, model, llm_timeout_s)
        action, reason, confidence = _parse_action_json(raw)
        _cache[line] = (action, reason)
        print(
            json.dumps(
                {
                    "news_llm": action,
                    "confidence": confidence,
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
) -> Decision:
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
        )
        decisions.append(d)

    sells = [d for d in decisions if d.side == "sell" and d.qty > 0]
    buys = [d for d in decisions if d.side == "buy" and d.qty > 0]
    if sells:
        return sells[0]
    if buys:
        return buys[0]
    return Decision("hold", reason="news: no actionable signal")
