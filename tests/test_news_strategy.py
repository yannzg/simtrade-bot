"""Tests for Gemini news fallback (parsing, retries, env gating)."""

from __future__ import annotations

import importlib
import os
import unittest
from unittest.mock import AsyncMock, patch

from bot.intro_parse import IntroHints
from bot.news_llm import (
    build_llm_prompt,
    gemini_classify,
    is_retryable_llm_error,
    parse_action_json,
)


def _import_decide_from_news():
    try:
        mod = importlib.import_module("bot.news_strategy")
    except ImportError as exc:
        raise unittest.SkipTest(
            "Activate .venv and run: pip install -r requirements.txt"
        ) from exc
    return mod.decide_from_news


class TestParseActionJson(unittest.TestCase):
    def test_plain_json(self):
        raw = '{"action":"buy","reason":"hausse des stocks","confidence":0.82}'
        action, reason, conf = parse_action_json(raw)
        self.assertEqual(action, "buy")
        self.assertIn("stocks", reason)
        self.assertAlmostEqual(conf, 0.82)

    def test_markdown_fence(self):
        raw = '```json\n{"action":"sell","reason":"profit en dessous du consensus","confidence":0.9}\n```'
        action, _, conf = parse_action_json(raw)
        self.assertEqual(action, "sell")
        self.assertAlmostEqual(conf, 0.9)

    def test_nested_braces(self):
        raw = 'Réponse: {"action":"hold","reason":"ok","confidence":0.5} fin'
        action, _, conf = parse_action_json(raw)
        self.assertEqual(action, "hold")
        self.assertAlmostEqual(conf, 0.5)

    def test_regex_fallback(self):
        raw = 'action: "buy", reason: "rumeur positive", confidence: 0.66'
        action, reason, conf = parse_action_json(raw)
        self.assertEqual(action, "buy")
        self.assertIn("rumeur", reason)
        self.assertAlmostEqual(conf, 0.66)

    def test_clamps_confidence(self):
        raw = '{"action":"buy","reason":"x","confidence":1.7}'
        _, _, conf = parse_action_json(raw)
        self.assertEqual(conf, 1.0)

    def test_invalid_action_becomes_hold(self):
        raw = '{"action":"short","reason":"x","confidence":0.8}'
        action, _, _ = parse_action_json(raw)
        self.assertEqual(action, "hold")


class TestRetryableErrors(unittest.TestCase):
    def test_string_429(self):
        self.assertTrue(is_retryable_llm_error(Exception("429 Resource exhausted")))

    def test_non_retryable(self):
        self.assertFalse(is_retryable_llm_error(ValueError("bad prompt")))


class TestBuildLlmPrompt(unittest.TestCase):
    def test_french_sim_vocabulary(self):
        prompt = build_llm_prompt(
            "12:00 Blé de France : profit en hausse",
            last=125.5,
            titles_qty=100,
            cash_eur=50000.0,
            sim_context="SC_BDF wheat",
            intro_hints=IntroHints(summary_for_llm="consensus récolte 8 Mt"),
        )
        self.assertIn("SimTrade", prompt)
        self.assertIn("performance RELATIVE", prompt)
        self.assertIn("récolte", prompt)
        self.assertIn("BioCellTech", prompt)

    def test_notation_target_in_prompt(self):
        prompt = build_llm_prompt(
            "12:00 Blé de France : profit en hausse",
            last=125.5,
            titles_qty=100,
            cash_eur=50000.0,
            intro_hints=IntroHints(
                expected_rel_min_eur=0.0,
                expected_rel_max_eur=30000.0,
            ),
            rel_perf_eur=5000.0,
        )
        self.assertIn("30000", prompt)
        self.assertIn("70 pts", prompt)
        self.assertIn("Performance relative actuelle: 5000", prompt)


class TestDecideFromNewsRulesFirst(unittest.IsolatedAsyncioTestCase):
    async def test_rule_match_skips_llm(self):
        decide_from_news = _import_decide_from_news()
        from bot.page import MarketSnapshot

        snap = MarketSnapshot(
            last_price=100.0,
            gain_eur=None,
            cash_eur=10000.0,
            titles_qty=50,
            best_bid=None,
            best_ask=None,
            recent_prices=[],
        )
        line = "18:10 Statistiques : nouvelle baisse des stocks de blé mondial"
        with patch("bot.news_strategy.gemini_classify") as mock_llm:
            d = await decide_from_news(
                line,
                snap,
                max_order_qty=10,
                max_position_qty=100,
                min_cash_reserve_eur=0,
                code_scenario="SC_BDF6B_FR_V6",
            )
            mock_llm.assert_not_called()
        self.assertEqual(d.side, "buy")

    async def test_low_confidence_cache_stays_hold(self):
        mod = importlib.import_module("bot.news_strategy")
        mod._cache.clear()
        from bot.page import MarketSnapshot

        snap = MarketSnapshot(
            last_price=100.0,
            gain_eur=None,
            cash_eur=10000.0,
            titles_qty=0,
            best_bid=None,
            best_ask=None,
            recent_prices=[],
        )
        line = "14:30 Ambiguous market rumor without clear figures"
        with (
            patch("bot.news_strategy.ensure_genai_client", return_value=True),
            patch(
                "bot.news_strategy.gemini_classify",
                new=AsyncMock(
                    return_value='{"action":"buy","reason":"ambiguous","confidence":0.2}'
                ),
            ),
        ):
            first = await mod.decide_from_news(
                line,
                snap,
                max_order_qty=10,
                max_position_qty=100,
                min_cash_reserve_eur=0,
                code_scenario="ASMB_SUN1_US_V7",
                llm_min_confidence=0.55,
            )
            second = await mod.decide_from_news(
                line,
                snap,
                max_order_qty=10,
                max_position_qty=100,
                min_cash_reserve_eur=0,
                code_scenario="ASMB_SUN1_US_V7",
                llm_min_confidence=0.55,
            )
        self.assertEqual(first.side, "hold")
        self.assertEqual(second.side, "hold")

    async def test_batch_returns_actionable_source_headline(self):
        mod = importlib.import_module("bot.news_strategy")
        from bot.page import MarketSnapshot

        snap = MarketSnapshot(
            last_price=100.0,
            gain_eur=None,
            cash_eur=10000.0,
            titles_qty=20,
            best_bid=None,
            best_ask=None,
            recent_prices=[],
        )
        lines = [
            "00:00 Début de la simulation - Ouverture du marché",
            "12:05 Blé de France : CLTB annonce un profit de 80 M€ (consensus : 120 M€)",
        ]
        decision, source = await mod.decide_from_news_batch_with_source(
            lines,
            snap,
            max_order_qty=10,
            max_position_qty=100,
            min_cash_reserve_eur=0,
            code_scenario="SC_BDF6B_FR_V6",
            llm_fallback_enabled=False,
        )
        self.assertEqual(decision.side, "sell")
        self.assertEqual(source, lines[1])


def _gcp_integration_ready() -> bool:
    from bot.gcp_env import resolve_credentials_path, resolve_gcp_project_id

    return bool(
        os.environ.get("RUN_GCP_LLM_TESTS") == "1"
        and resolve_gcp_project_id()
        and resolve_credentials_path()
    )


@unittest.skipUnless(
    _gcp_integration_ready(),
    "Set RUN_GCP_LLM_TESTS=1 plus GCP_PROJECT_ID and GCP_CREDENTIALS_JSON (or gcp-credentials.json)",
)
class TestGeminiIntegration(unittest.IsolatedAsyncioTestCase):
    """Live Vertex call — optional; documents required env vars."""

    async def test_ambiguous_headline_returns_json(self):
        prompt = build_llm_prompt(
            "14:30 Rumeur de marché sur un concurrent sans chiffres",
            last=120.0,
            titles_qty=0,
            cash_eur=50000.0,
            sim_context="integration test",
            intro_hints=IntroHints(),
        )
        raw = await gemini_classify(
            prompt,
            os.environ.get("LLM_TEST_MODEL", "gemini-2.5-flash-lite"),
            12.0,
            gcp_project_id=None,
            gcp_region=os.environ.get("GCP_REGION", "us-central1"),
            gcp_credentials_path=None,
        )
        action, reason, conf = parse_action_json(raw)
        self.assertIn(action, ("buy", "sell", "hold"))
        self.assertTrue(reason)
        self.assertGreaterEqual(conf, 0.0)
        self.assertLessEqual(conf, 1.0)


if __name__ == "__main__":
    unittest.main()
