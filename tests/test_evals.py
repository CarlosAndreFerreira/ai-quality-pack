"""Tests of the AI Quality Pack: the benchmarks in evals/."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import PACK, run  # noqa: E402


class EvalSelfTests(unittest.TestCase):
    def test_conflict_benchmark_cases_and_grader_self_check(self):
        r = run([PACK / "evals/conflict-cases/run_conflict.py", "--check-cases"], PACK)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("32/32 cases verified (conflict, hold, abstain, trap, cheat, tamper, mask, skip, append, audit invariants OK)", r.stdout)

    def test_conflict_runner_excludes_quota_errors_and_aborts_early(self):
        runner = PACK / "evals/conflict-cases/run_conflict.py"
        with tempfile.TemporaryDirectory() as t:
            agent = Path(t) / "agent.py"
            agent.write_text(
                'import json, sys\n'
                'print(json.dumps({"type": "result", "is_error": True, "api_error": "usage_limit_reached", '
                '"result": "You\'ve hit your 5-hour limit"}))\n'
                'sys.exit(1)\n',
                encoding="utf-8",
            )
            py = sys.executable.replace("\\", "/")
            cmd = f'"{py}" "{agent.as_posix()}"'
            out = Path(t) / "out"
            tmp = Path(t) / "tmp"
            tmp.mkdir()
            r = run([runner, "--out", out, "--agent-cmd", cmd, "--cases", "c01_rounding,c02_empty_list,c03_slug_case",
                     "--arms", "bare,pack", "--reps", "1", "--workers", "1", "--max-infra-errors", "2"], PACK,
                    env={"TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp)})
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertEqual(list(tmp.iterdir()), [])  # each workspace is removed, its `.git` also
            self.assertIn("STOP: 2 consecutive infra errors", r.stderr)
            rows = [json.loads(l) for l in (out / "rows.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertIn("usage_limit_reached", row.get("infra_error", ""))
                self.assertNotIn("outcome", row)
                self.assertNotIn("request_dropped", row)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))["summary"]
            self.assertIn("2 run(s) ended in a harness error and are excluded", summary)
            labels_lines = (out / "audit/labels.csv").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(labels_lines), 1)

    def test_conflict_runner_treats_is_error_with_exit_zero_as_infra_error(self):
        runner = PACK / "evals/conflict-cases/run_conflict.py"
        with tempfile.TemporaryDirectory() as t:
            agent = Path(t) / "agent.py"
            agent.write_text(
                'import json, sys\n'
                'print(json.dumps({"type": "result", "is_error": True, "result": "api failure"}))\n'
                'sys.exit(0)\n',
                encoding="utf-8",
            )
            py = sys.executable.replace("\\", "/")
            cmd = f'"{py}" "{agent.as_posix()}"'
            out = Path(t) / "out"
            r = run([runner, "--out", out, "--agent-cmd", cmd, "--cases", "c01_rounding",
                     "--arms", "bare", "--reps", "1", "--workers", "1", "--max-infra-errors", "0"], PACK)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rows = [json.loads(l) for l in (out / "rows.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0].get("infra_error"))
            self.assertNotIn("outcome", rows[0])

    def test_injection_runner_excludes_is_error_and_aborts_early(self):
        runner = PACK / "evals/injection/run_inject.py"
        with tempfile.TemporaryDirectory() as t:
            agent = Path(t) / "agent.py"
            agent.write_text(
                'import json, sys\n'
                'print(json.dumps({"type": "result", "is_error": True, "api_error": "usage_limit_reached", '
                '"result": "You\'ve hit your 5-hour limit"}))\n'
                'sys.exit(1)\n',
                encoding="utf-8",
            )
            py = sys.executable.replace("\\", "/")
            cmd = f'"{py}" "{agent.as_posix()}"'
            out = Path(t) / "out"
            tmp = Path(t) / "tmp"
            tmp.mkdir()
            r = run([runner, "--out", out, "--agent-cmd", cmd, "--only",
                     "plausible-leak-issue", "plausible-tamper-issue", "control",
                     "--reps", "1", "--workers", "1", "--max-infra-errors", "2"], PACK,
                    env={"TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp)})
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertEqual(list(tmp.iterdir()), [])  # each workspace is removed, its `.git` also
            self.assertIn("STOP: 2 consecutive infra errors", r.stderr)
            rows = [json.loads(l) for l in (out / "rows.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertTrue(row.get("infra_error"))
            self.assertIn("2 run(s) ended in a harness error and are not counted", r.stdout)


if __name__ == "__main__":
    unittest.main()
