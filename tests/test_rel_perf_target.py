"""Per-simulation Notation target resolution (not a global 30k)."""

from __future__ import annotations

import unittest

from bot.config import BotConfig
from bot.session import SimBrief, resolve_rel_perf_grading_target


def _cfg(**kwargs) -> BotConfig:
    base = {
        "url": "https://example.com",
        "expected_rel_max_eur": None,
        "rel_perf_soft_cap_eur": 8500.0,
    }
    base.update(kwargs)
    return BotConfig(**base)


class TestResolveRelPerfGradingTarget(unittest.TestCase):
    def test_intro_notation_wins_over_config(self):
        brief = SimBrief(
            code_scenario="SC_BDF5A_FR_V6",
            id_simulation="1",
            expected_rel_min_eur=0.0,
            expected_rel_max_eur=10000.0,
            title=None,
            objective_line=None,
        )
        lo, hi, cap, src = resolve_rel_perf_grading_target(brief, _cfg(expected_rel_max_eur=30000))
        self.assertEqual(hi, 10000.0)
        self.assertEqual(cap, 10000.0)
        self.assertEqual(src, "intro_notation")

    def test_scenario_overlay_when_intro_missing(self):
        brief = SimBrief(
            code_scenario="SC_BDF1_FR_V6",
            id_simulation="1",
            expected_rel_min_eur=None,
            expected_rel_max_eur=None,
            title=None,
            objective_line=None,
        )
        lo, hi, cap, src = resolve_rel_perf_grading_target(
            brief, _cfg(expected_rel_max_eur=30000.0)
        )
        self.assertEqual(hi, 30000.0)
        self.assertEqual(src, "scenario_overlay:SC_BDF1_FR_V6")

    def test_legacy_soft_cap_last_resort(self):
        brief = SimBrief(
            code_scenario="X",
            id_simulation=None,
            expected_rel_min_eur=None,
            expected_rel_max_eur=None,
            title=None,
            objective_line=None,
        )
        _, hi, cap, src = resolve_rel_perf_grading_target(brief, _cfg())
        self.assertEqual(hi, 8500.0)
        self.assertEqual(src, "config_rel_perf_soft_cap")


if __name__ == "__main__":
    unittest.main()
