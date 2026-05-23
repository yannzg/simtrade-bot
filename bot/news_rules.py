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
    "rappel de votre objectif",
    "ag aujourd",
    "fermeture du marché",
    "fermeture du marche",
    "femeture",
    "fin de la simulation",
    "consensus de marché sur",  # teaser before numbers — unless Mt in line
)

# Scenario family prefixes (codeScenario from Trading URL / intro scrape).
_BDF_PREFIXES = ("SC_BDF", "SC_BLE")
_BPZ_PREFIXES = ("SC_BPZ",)
_SUN_PREFIXES = ("SC_SUN", "ASMB_SUN")
_BIO_PREFIXES = ("SC_BIO", "ASMB_EXP_BCT", "ASMB_BCT")
_NFD_PREFIXES = ("SC_NFD", "ASMB_NFD")
_FX_PREFIXES = ("SC_FX", "ASMB_FX", "SC_FOREX")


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


def scenario_family(code_scenario: str | None) -> str:
    """bdf | sun | bio | nfd | fx | unknown — used for routing and tests."""
    if not code_scenario:
        return "unknown"
    up = code_scenario.upper()
    if any(up.startswith(p) for p in _BDF_PREFIXES):
        return "bdf"
    if any(up.startswith(p) for p in _BPZ_PREFIXES):
        return "bpz"
    if any(up.startswith(p) for p in _SUN_PREFIXES):
        return "sun"
    if any(up.startswith(p) for p in _BIO_PREFIXES):
        return "bio"
    if any(up.startswith(p) for p in _NFD_PREFIXES):
        return "nfd"
    if any(up.startswith(p) for p in _FX_PREFIXES):
        return "fx"
    return "unknown"


def _scenario_uses_bdf_rules(code_scenario: str | None) -> bool:
    return scenario_family(code_scenario) == "bdf"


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
    if consensus_profit is None and profit is not None:
        consensus_profit = hints.consensus_profit_meur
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


def match_bpz_rules(headline: str, hints: IntroHints) -> RuleResult | None:
    """Restaurant / BPZ sims — not wheat. Respect min-shares objectives."""
    line = re.sub(r"\s+", " ", (headline or "").strip())
    low = line.lower()

    min_shares = hints.min_shares_target
    m_obj = re.search(
        r"détenir au moins\s+([\d\s\u202f]+)\s+actions",
        low,
    )
    if m_obj:
        try:
            min_shares = int(re.sub(r"\s", "", m_obj.group(1)))
        except ValueError:
            pass

    if "rappel de votre objectif" in low or "détenir au moins" in low:
        if min_shares and min_shares >= 1500:
            return RuleResult(
                "hold",
                f"Objective: hold ≥{min_shares} shares — do not reduce on reminder",
                0.95,
                "bpz_objective_reminder",
            )

    if "hausse de la tva" in low and "restauration" in low:
        return RuleResult(
            "sell",
            "VAT hike rumor for restaurants — bearish for BPZ",
            0.85,
            "bpz_vat_rumor",
        )

    if ("recommandation" in low or "gs " in low or "goldman" in low) and (
        "neutre" in low or "négatif" in low or "negatif" in low or "abaisse" in low
    ):
        return RuleResult(
            "sell",
            "Analyst downgrade — bearish short term",
            0.88,
            "bpz_downgrade",
        )

    if "hausse du moral" in low or "moral des ménages" in low:
        return RuleResult(
            "buy",
            "Consumer confidence up — supportive for restaurants",
            0.8,
            "bpz_consumer_moral",
        )

    return None


def match_sun_rules(headline: str, hints: IntroHints) -> RuleResult | None:
    """
    SunCar / tender sims. Add rules when docs/samples/news-lines-sun*.txt exists.
    See docs/samples/TODO-ASMB_SUN1.md.
    """
    _ = headline, hints
    return None


def match_bio_rules(headline: str, hints: IntroHints) -> RuleResult | None:
    """
    BioCellTech — compliance-first pack when samples exist.
    See docs/samples/TODO-ASMB_EXP_BCT6.md.
    """
    _ = headline, hints
    return RuleResult(
        "hold",
        "BioCellTech headlines need public/private ticker-color context; hold for compliance",
        1.0,
        "bio_compliance_hold",
    )


def match_nfd_rules(headline: str, hints: IntroHints) -> RuleResult | None:
    """NutriFood AG / sustainability headlines — stub until samples."""
    _ = headline, hints
    return None


def match_fx_rules(headline: str, hints: IntroHints) -> RuleResult | None:
    """FX scenario headlines — stub until samples."""
    _ = headline, hints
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

    family = scenario_family(code_scenario)
    if family == "bdf":
        return match_bdf_rules(headline, hints)
    if family == "bpz":
        return match_bpz_rules(headline, hints)
    if family == "sun":
        return match_sun_rules(headline, hints)
    if family == "bio":
        return match_bio_rules(headline, hints)
    if family == "nfd":
        return match_nfd_rules(headline, hints)
    if family == "fx":
        return match_fx_rules(headline, hints)
    return None
