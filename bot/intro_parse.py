from __future__ import annotations

import re
from dataclasses import dataclass

from .parse import parse_euro_number


@dataclass(frozen=True)
class IntroHints:
    """Structured facts scraped from scenario/presentation intro text."""

    consensus_harvest_mt: float | None = None
    consensus_profit_meur: float | None = None
    summary_for_llm: str = ""


def _parse_mt(text: str) -> float | None:
    m = re.search(r"(\d+(?:[,.]\d+)?)\s*Mt\b", text, re.I)
    if not m:
        return None
    raw = m.group(1).replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def _parse_meur_after_consensus(text: str) -> float | None:
    m = re.search(
        r"consensus[^.]{0,120}?(\d+(?:[,.]\d+)?)\s*M\s*€",
        text,
        re.I | re.S,
    )
    if not m:
        return None
    raw = m.group(1).replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def parse_intro_hints(intro_text: str) -> IntroHints:
    t = (intro_text or "").replace("\u202f", " ").replace("\xa0", " ")

    harvest_mt: float | None = None
    for pat in (
        r"récolte[^.\n]{0,100}?(\d+(?:[,.]\d+)?)\s*Mt",
        r"estimée à\s*(\d+(?:[,.]\d+)?)\s*Mt",
        r"(\d+(?:[,.]\d+)?)\s*Mt[^.\n]{0,40}consensus",
    ):
        m = re.search(pat, t, re.I | re.S)
        if m:
            raw = m.group(1).replace(",", ".")
            try:
                harvest_mt = float(raw)
                break
            except ValueError:
                pass

    profit_meur = _parse_meur_after_consensus(t)
    if profit_meur is None:
        m = re.search(r"profit[^.]{0,80}?(\d+)\s*M\s*€", t, re.I)
        if m:
            try:
                profit_meur = float(m.group(1))
            except ValueError:
                pass

    parts: list[str] = []
    if harvest_mt is not None:
        parts.append(f"Market consensus wheat harvest ≈ {harvest_mt:g} Mt.")
    if profit_meur is not None:
        parts.append(f"Consensus earnings/profit reference ≈ {profit_meur:g} M€.")
    summary = " ".join(parts)[:500]

    return IntroHints(
        consensus_harvest_mt=harvest_mt,
        consensus_profit_meur=profit_meur,
        summary_for_llm=summary,
    )


def parse_harvest_mt_from_headline(headline: str) -> float | None:
    low = headline.lower()
    if "récolte" not in low and "recolte" not in low:
        return None
    return _parse_mt(headline)
