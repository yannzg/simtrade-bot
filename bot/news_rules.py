from __future__ import annotations

import re
from dataclasses import dataclass

from .intro_parse import IntroHints, parse_harvest_mt_from_headline

# Lines that never carry tradeable edge (open/close, teasers, reminders).
INFO_PATTERNS = (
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
    "consensus de marché sur",  # teaser before numbers — unless Mt in line
)

# Scenario families that use wheat/BDF rule packs.
_BDF_PREFIXES = ("SC_BDF", "SC_BPZ", "SC_BLE")


@dataclass(frozen=True)
class RuleResult:
    action: str  # buy | sell | hold
    reason: str
    confidence: float = 1.0
    rule_id: str = ""


def is_informational_headline(headline: str) -> bool:
    low = re.sub(r"\s+", " ", (headline or "").strip()).lower()
    if not low:
        return True
    if parse_harvest_mt_from_headline(headline) is not None:
        return False
    if re.search(r"\d+(?:[,.]\d+)?\s*Mt", low):
        return False
    if re.search(r"profit de \d+", low) or re.search(r"consensus\s*:\s*\d+", low):
        return False
    for pat in INFO_PATTERNS:
        if pat in low:
            return True
    if "conforme aux attentes" in low or "faible impact" in low:
        return True
    return False


def _scenario_uses_bdf_rules(code_scenario: str | None) -> bool:
    if not code_scenario:
        return True  # default wheat pack when unknown
    up = code_scenario.upper()
    return any(up.startswith(p) for p in _BDF_PREFIXES)


def _parse_profit_meur(headline: str) -> float | None:
    m = re.search(r"profit de (\d+(?:[,.]\d+)?)\s*M", headline, re.I)
    if m:
        return float(m.group(1).replace(",", "."))
    return None


def _parse_consensus_profit_meur(headline: str) -> float | None:
    m = re.search(r"consensus\s*:\s*(\d+(?:[,.]\d+)?)\s*M", headline, re.I)
    if m:
        return float(m.group(1).replace(",", "."))
    return None


def match_bdf_rules(headline: str, hints: IntroHints) -> RuleResult | None:
    """
    Fast deterministic rules for Blé de France / wheat sims.
    Returns None if no rule matched (caller should use LLM).
    """
    line = re.sub(r"\s+", " ", (headline or "").strip())
    low = line.lower()

    # --- Bearish ---
    if "baisse des subventions" in low or (
        "subventions" in low and "européen" in low and "baisse" in low
    ):
        return RuleResult("sell", "EU wheat subsidy cut — bearish", 0.95, "bdf_subsidy_cut")

    if ("difficulté" in low or "difficulte" in low) and "financ" in low:
        return RuleResult("sell", "Financing stress rumor — bearish", 0.9, "bdf_financing")

    if ("bpn" in low or "recommandation" in low) and (
        "neutre" in low or "négatif" in low or "negatif" in low or "dégrad" in low
    ):
        return RuleResult("sell", "Analyst downgrade to neutral/negative — bearish", 0.95, "bdf_downgrade")

    harvest_mt = parse_harvest_mt_from_headline(line)
    if harvest_mt is not None:
        consensus = hints.consensus_harvest_mt
        if consensus is not None:
            if harvest_mt > consensus * 1.02:
                return RuleResult(
                    "sell",
                    f"Harvest {harvest_mt:g} Mt above consensus {consensus:g} Mt — oversupply",
                    0.98,
                    "bdf_harvest_beat",
                )
            if harvest_mt < consensus * 0.98:
                return RuleResult(
                    "buy",
                    f"Harvest {harvest_mt:g} Mt below consensus {consensus:g} Mt — tight supply",
                    0.98,
                    "bdf_harvest_miss",
                )
            return RuleResult(
                "hold",
                f"Harvest {harvest_mt:g} Mt in line with consensus {consensus:g} Mt",
                0.9,
                "bdf_harvest_inline",
            )

    if "récolte estimée à" in low or "recolte estimee a" in low:
        m = re.search(r"(\d+(?:[,.]\d+)?)\s*Mt", low)
        if m:
            val = float(m.group(1).replace(",", "."))
            if hints.consensus_harvest_mt and val > hints.consensus_harvest_mt * 1.02:
                return RuleResult(
                    "sell",
                    f"Announced harvest {val:g} Mt above intro consensus",
                    0.95,
                    "bdf_harvest_announce",
                )

    profit = _parse_profit_meur(line)
    consensus_profit = _parse_consensus_profit_meur(line)
    if profit is not None and consensus_profit is not None and profit < consensus_profit * 0.95:
        return RuleResult(
            "sell",
            f"Earnings {profit:g} M€ below consensus {consensus_profit:g} M€ — miss",
            0.98,
            "bdf_earnings_miss",
        )

    # --- Bullish ---
    if "sécheresse" in low or "secheresse" in low or "sécher" in low:
        if "alarmiste" in low or "prolongée" in low or "prolongee" in low or "états-unis" in low:
            return RuleResult("buy", "US drought stress — bullish wheat price", 0.92, "bdf_drought")

    if ("baisse des stocks" in low and ("blé" in low or "ble" in low)) or (
        ("stocks de blé" in low or "stocks de ble" in low) and "baisse" in low
    ):
        return RuleResult("buy", "Lower global wheat stocks — supply tightness", 0.88, "bdf_stocks_down")

    if profit is not None and consensus_profit is not None and profit > consensus_profit * 1.05:
        return RuleResult(
            "buy",
            f"Earnings {profit:g} M€ beat consensus {consensus_profit:g} M€",
            0.98,
            "bdf_earnings_beat",
        )

    # --- Neutral hold (matched, skip LLM) ---
    if "conforme aux attentes" in low:
        return RuleResult("hold", "Harvest/figures in line with market expectations", 0.9, "bdf_inline_expectations")

    if "faible impact" in low:
        return RuleResult("hold", "Low market impact headline", 0.85, "bdf_low_impact")

    if "consensus de marché" in low and harvest_mt is None:
        return RuleResult(
            "hold",
            "Consensus headline without figures yet",
            0.85,
            "bdf_consensus_teaser",
        )

    return None


def match_news_rules(
    headline: str,
    *,
    code_scenario: str | None,
    hints: IntroHints,
) -> RuleResult | None:
    """Return rule result, or None to fall back to LLM."""
    if is_informational_headline(headline):
        return RuleResult("hold", "informational headline", 1.0, "info_filter")

    if _scenario_uses_bdf_rules(code_scenario):
        return match_bdf_rules(headline, hints)

    return None
