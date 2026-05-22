"""Smoke tests for scripts/postmortem.py."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "artifacts" / "run-10525.jsonl"


class PostmortemScriptTest(unittest.TestCase):
    def test_postmortem_runs_on_fixture(self) -> None:
        self.assertTrue(FIXTURE.is_file())
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "postmortem.py"), str(FIXTURE)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        out = proc.stdout
        self.assertIn("Postmortem:", out)
        self.assertIn("News timeline", out)
        self.assertIn("rule vs LLM", out)
        self.assertIn("Relative performance", out)


if __name__ == "__main__":
    unittest.main()
