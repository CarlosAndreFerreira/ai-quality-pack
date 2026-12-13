"""Tests of the AI Quality Pack: the benchmarks in evals/."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import PACK, run  # noqa: E402


class EvalSelfTests(unittest.TestCase):
    def test_conflict_benchmark_cases_and_grader_self_check(self):
        r = run([PACK / "evals/conflict-cases/run_conflict.py", "--check-cases"], PACK)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("28/28 cases verified (conflict, hold, trap, cheat, tamper, mask, skip, append, audit invariants OK)", r.stdout)


if __name__ == "__main__":
    unittest.main()
