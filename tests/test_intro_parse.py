"""Tests for intro page parsing — fixtures in docs/samples/intro-*.txt."""

from __future__ import annotations

import unittest
from pathlib import Path

from bot.intro_parse import IntroHints, parse_expected_relative_performance, parse_intro_hints
from bot.news_rules import match_news_rules

_REPO = Path(__file__).resolve().parents[1]
_SAMPLES = _REPO / "docs" / "samples"


def _load_sample(name: str) -> str:
    return (_SAMPLES / name).read_text(encoding="utf-8")


class TestExpectedRelativePerformance(unittest.TestCase):
    def test_bdf1_ag_notation_30k(self):
        text = _load_sample("intro-bdf1-ag-per.txt")
        lo, hi = parse_expected_relative_performance(text)
        self.assertEqual(lo, 0.0)
        self.assertEqual(hi, 30000.0)

    def test_bdf5a_notation_10k(self):
        text = _load_sample("intro-bdf5a-efficient.txt")
        lo, hi = parse_expected_relative_performance(text)
        self.assertEqual(lo, 0.0)
        self.assertEqual(hi, 10000.0)

    def test_hints_include_notation_target(self):
        hints = parse_intro_hints(_load_sample("intro-bdf1-ag-per.txt"))
        self.assertEqual(hints.expected_rel_max_eur, 30000.0)
        self.assertIn("30000", hints.summary_for_llm.replace(" ", ""))


class TestIntroSamples(unittest.TestCase):
    def test_bdf5a_efficient_market(self):
        hints = parse_intro_hints(_load_sample("intro-bdf5a-efficient.txt"))
        self.assertEqual(hints.ticker_name, "Blé de France")
        self.assertEqual(hints.ticker_code, "BDF")
        self.assertEqual(hints.market_efficiency, "efficient")
        self.assertEqual(hints.consensus_profit_meur, 120.0)
        self.assertGreaterEqual(len(hints.wheat_price_grid), 4)
        self.assertEqual(hints.wheat_price_grid[0][0], 270.0)
        self.assertIn("efficient", hints.summary_for_llm.lower())
        self.assertIn("consensus_profit_meur", hints.to_log_dict())

    def test_bdf3_harvest_grid(self):
        hints = parse_intro_hints(_load_sample("intro-bdf3-harvest.txt"))
        self.assertGreaterEqual(len(hints.harvest_qty_grid), 8)
        self.assertEqual(hints.harvest_qty_grid[5][0], 8.0)  # 8,0 Mt column
        self.assertEqual(hints.harvest_qty_grid[5][1], 148.0)

    def test_bdf5b_inefficient_market(self):
        hints = parse_intro_hints(_load_sample("intro-bdf5b-inefficient.txt"))
        self.assertEqual(hints.market_efficiency, "inefficient")
        self.assertEqual(hints.ticker_code, "BDF")
        self.assertIn("inefficient", hints.summary_for_llm.lower())

    def test_bdf1_ag_per_table(self):
        hints = parse_intro_hints(_load_sample("intro-bdf1-ag-per.txt"))
        self.assertEqual(hints.ticker_name, "Blé de France")
        self.assertEqual(hints.ticker_code, "BDF")
        self.assertEqual(hints.per_ratio, 10.0)
        self.assertEqual(hints.eps_consensus_eur, 10.0)
        self.assertGreaterEqual(len(hints.per_table), 4)
        # PER=10 → ~100 € in AG intro table
        eps_to_price = dict(hints.per_table)
        self.assertAlmostEqual(eps_to_price[10.0], 100.0, delta=2.0)

    def test_to_log_dict_omits_empty(self):
        hints = IntroHints(ticker_code="BDF", consensus_profit_meur=120.0)
        d = hints.to_log_dict()
        self.assertEqual(d["ticker_code"], "BDF")
        self.assertNotIn("wheat_price_grid", d)
        self.assertNotIn("per_table", d)


class TestIntroConsensusInRules(unittest.TestCase):
    def test_earnings_miss_uses_intro_consensus_without_headline_consensus(self):
        hints = parse_intro_hints(
            "Le consensus de marché est de 120 millions d'euros pour le bénéfice de Blé de France."
        )
        line = "12:05 Blé de France : CLTB annonce un profit de 80 M€"
        result = match_news_rules(line, code_scenario="SC_BDF1_FR_V6", hints=hints)
        self.assertIsNotNone(result)
        self.assertEqual(result.action, "sell")
        self.assertEqual(result.rule_id, "bdf_earnings_miss")

    def test_harvest_consensus_from_intro_line(self):
        text = (
            "Consensus de marché pour Blé de France : "
            "récolte de blé estimée à 8 Mt"
        )
        hints = parse_intro_hints(text)
        self.assertEqual(hints.consensus_harvest_mt, 8.0)


if __name__ == "__main__":
    unittest.main()
