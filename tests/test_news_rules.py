"""Regression tests for BDF/wheat news rules — one case per sample headline."""

from __future__ import annotations

import unittest
from pathlib import Path

from bot.intro_parse import IntroHints
from bot.news_rules import (
    is_informational_headline,
    match_news_rules,
    scenario_family,
)

_REPO = Path(__file__).resolve().parents[1]
_SCENARIO = "SC_BDF6B_FR_V6"
_HINTS = IntroHints(consensus_harvest_mt=8.0, consensus_profit_meur=120.0)


def _match(line: str):
    return match_news_rules(line, code_scenario=_SCENARIO, hints=_HINTS)


# (fixture id, headline, expected action) — mirrors docs/samples/news-lines*.txt
SAMPLE_HEADLINES: list[tuple[str, str, str]] = [
    # docs/samples/news-lines.txt
    (
        "opening",
        "00:00 Début de la simulation - Ouverture du marché",
        "hold",
    ),
    (
        "technical_note",
        "04:00 Note technique : le prix du blé",
        "hold",
    ),
    (
        "consensus_teaser",
        "02:00 Consensus de marché sur Blé de France",
        "hold",
    ),
    (
        "ag_reminder",
        "09:00 Rappel : Blé de France : AG aujourd'hui à 11h00",
        "hold",
    ),
    (
        "global_stocks_down",
        "18:10 Statistiques : nouvelle baisse des stocks de blé mondial",
        "buy",
    ),
    (
        "us_drought",
        "06:00 Weather market : prévisions alarmistes de sécheresse prolongée aux Etats-Unis",
        "buy",
    ),
    (
        "earnings_miss",
        "12:05 Blé de France : CLTB annonce un profit de 80 M€ (consensus : 120 M€)",
        "sell",
    ),
    # docs/samples/news-lines-bdf-harvest.txt
    (
        "consensus_harvest_8mt",
        "02:00 Consensus de marché pour Blé de France : récolte de blé estimée à 8 Mt",
        "hold",
    ),
    (
        "harvest_beat_86mt",
        "05:00 Annonce de Blé de France : récolte estimée à 8,6 Mt",
        "sell",
    ),
    (
        "harvest_inline_expectations",
        "06:00 Blé de France : estimation de la récolte conforme aux attentes du marché",
        "hold",
    ),
    (
        "subsidy_cut",
        "07:30 Baisse des subventions européennes pour la filière blé",
        "sell",
    ),
    (
        "low_impact_investments",
        "11:00 Blé de France : faible impact des investissements sur la rentabilité",
        "hold",
    ),
    (
        "financing_stress",
        "16:00 Rumeur de marché : Blé de France en difficulté pour se financer",
        "sell",
    ),
    (
        "analyst_downgrade",
        '20:00 Blé de France : BPN passe sa recommandation de "positif" à "neutre" '
        "avec objectif de prix à 130 €",
        "sell",
    ),
]


class TestSampleHeadlines(unittest.TestCase):
    """One subtest per headline in docs/samples/news-lines*.txt."""

    def test_headline_action(self):
        for fixture_id, line, expected in SAMPLE_HEADLINES:
            with self.subTest(fixture_id=fixture_id):
                result = _match(line)
                self.assertIsNotNone(
                    result,
                    f"headline must not fall through to LLM: {line!r}",
                )
                self.assertEqual(
                    result.action,
                    expected,
                    f"{fixture_id}: got {result.rule_id} — {result.reason}",
                )


class TestScenarioFamilies(unittest.TestCase):
    def test_family_routing(self):
        self.assertEqual(scenario_family("SC_BDF6B_FR_V6"), "bdf")
        self.assertEqual(scenario_family("ASMB_SUN1_US_V7"), "sun")
        self.assertEqual(scenario_family("ASMB_EXP_BCT6_US_V1"), "bio")
        self.assertEqual(scenario_family("ASMB_NFD3_US_V1"), "nfd")
        self.assertEqual(scenario_family(None), "unknown")

    def test_non_bdf_tradeable_headline_falls_through_to_llm(self):
        line = "14:00 SunCar: board recommends accepting the tender at 118 euros"
        result = match_news_rules(
            line,
            code_scenario="ASMB_SUN1_US_V7",
            hints=_HINTS,
        )
        self.assertIsNone(result)

    def test_bio_headline_holds_without_public_private_context(self):
        result = match_news_rules(
            "10:00 BioCellTech: clinical trial update",
            code_scenario="ASMB_EXP_BCT6_US_V1",
            hints=_HINTS,
        )
        self.assertIsNotNone(result)
        self.assertEqual(result.action, "hold")
        self.assertEqual(result.rule_id, "bio_compliance_hold")


class TestNewsRulesEdgeCases(unittest.TestCase):
    def test_opening_is_informational(self):
        line = "00:00 Début de la simulation - Ouverture du marché"
        self.assertTrue(is_informational_headline(line))

    def test_harvest_beat_rule_id(self):
        line = "05:00 Annonce de Blé de France : récolte estimée à 8,6 Mt"
        result = _match(line)
        self.assertIsNotNone(result)
        self.assertEqual(result.action, "sell")
        self.assertEqual(result.rule_id, "bdf_harvest_beat")

    def test_consensus_harvest_inline_rule_id(self):
        line = (
            "02:00 Consensus de marché pour Blé de France : "
            "récolte de blé estimée à 8 Mt"
        )
        result = _match(line)
        self.assertIsNotNone(result)
        self.assertEqual(result.action, "hold")
        self.assertEqual(result.rule_id, "bdf_harvest_inline")

    def test_earnings_beat_buy(self):
        line = "12:05 Blé de France : profit de 130 M€ (consensus : 120 M€)"
        result = _match(line)
        self.assertIsNotNone(result)
        self.assertEqual(result.action, "buy")
        self.assertEqual(result.rule_id, "bdf_earnings_beat")

    def test_sample_files_cover_all_cases(self):
        """Guard: every non-comment line in sample files has a test case."""
        expected_lines: set[str] = {line for _, line, _ in SAMPLE_HEADLINES}
        for rel in ("docs/samples/news-lines.txt", "docs/samples/news-lines-bdf-harvest.txt"):
            path = _REPO / rel
            for raw in path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                self.assertIn(
                    line,
                    expected_lines,
                    f"missing test for sample headline in {rel}: {line!r}",
                )


if __name__ == "__main__":
    unittest.main()
