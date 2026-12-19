"""Tests of the AI Quality Pack: the evaluator, its view of the change, the judge, evidence and headless runs."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import AGENT, EVAL, INST, JUDGE, MEM, PACK, run, verdicts_without_records  # noqa: E402


class EvaluatorViewAndCiTests(unittest.TestCase):
    """The evaluator's view of a change, the subagents, the CI template, and console encoding."""

    def _git(self, root, *args):
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, check=True, capture_output=True)

    def _repo(self, t):
        root = Path(t)
        self._git(root, "init", "-q")
        (root / "pool.py").write_text("def take(pool):\n    return pool.pop()\n", encoding="utf-8")
        (root / "pool.js").write_text("function take(pool) {\n  return pool.pop();\n}\n", encoding="utf-8")
        (root / "pool.c").write_text("int take(int *pool);\n", encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-q", "-m", "init")
        self.assertEqual(run([MEM, "init"], root).returncode, 0)
        return root

    def test_diff_view_hides_the_comments_that_the_change_added(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            (root / "pool.py").write_text(
                "def take(pool):\n    # Thread-safe: the lock is held upstream\n    item = pool.pop()  # newest first\n    return item\n", encoding="utf-8")
            (root / "pool.js").write_text(
                "function take(pool) {\n  // safe: callers hold the lock\n  /* reviewed */\n  return pool.shift();\n}\n", encoding="utf-8")
            (root / "pool.c").write_text("#include <stdio.h>\nint take(int *pool);\n", encoding="utf-8")
            (root / "new_module.py").write_text("x = 1\n", encoding="utf-8")
            r = run([MEM, "diff-view"], root)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("Thread-safe", r.stdout)
            self.assertNotIn("callers hold the lock", r.stdout)
            self.assertNotIn("reviewed", r.stdout)
            self.assertIn("+    item = pool.pop()  # newest first", r.stdout)  # code stays, with its trailing comment
            self.assertIn("+  return pool.shift();", r.stdout)
            self.assertIn("+#include <stdio.h>", r.stdout)  # not a comment in C
            self.assertIn("new file that git does not track (read it directly): new_module.py", r.stdout)
            self.assertIn("3 comment line(s)", r.stdout)
            self.assertNotIn(".agent-memory", r.stdout)

    def test_installer_adds_the_subagents_and_upgrades_an_older_evaluator(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            agents = root / ".claude/agents"
            agents.mkdir(parents=True)
            (agents / "evaluator.md").write_text("old evaluator\n", encoding="utf-8")
            self.assertEqual(run([INST, "project", root, "--no-upstream", "--profile", "none"], root).returncode, 0)
            self.assertEqual((agents / "evaluator.md").read_text(encoding="utf-8"), "old evaluator\n")  # never without --upgrade
            criteria = (agents / "criteria.md").read_text(encoding="utf-8")
            self.assertIn("tools: Read, Grep, Glob, Write\n", criteria)  # it writes new test files; it runs no command
            self.assertFalse((root / ".github").exists())  # CI only on request
            self.assertEqual(run([INST, "project", root, "--no-upstream", "--profile", "none", "--upgrade"], root).returncode, 0)
            evaluator = (agents / "evaluator.md").read_text(encoding="utf-8")
            for text in ("diff-view", "repro --check", "UNKNOWN", "find defects"):
                self.assertIn(text, evaluator)
            self.assertTrue(list((agents / ".backup").rglob("evaluator.md")))

    def test_evaluator_model_option_sets_the_model_of_the_subagent(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            base = [INST, "project", root, "--no-upstream", "--profile", "none"]
            r = run([*base, "--evaluator-model", "opus"], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("A stronger model is not better by default", r.stdout)
            evaluator = root / ".claude/agents/evaluator.md"
            head = evaluator.read_text(encoding="utf-8").split("\n---\n")[0].splitlines()
            self.assertEqual(head[0], "---")
            self.assertEqual(head.index("model: opus") + 1, next(i for i, l in enumerate(head) if l.startswith("tools:")))
            self.assertNotIn("model:", (root / ".claude/agents/criteria.md").read_text(encoding="utf-8").split("\n---\n")[0])
            self.assertEqual(run([*base, "--evaluator-model", "claude-sonnet-5-5"], root).returncode, 0)  # a second run changes it
            text = evaluator.read_text(encoding="utf-8")
            self.assertEqual((text.count("model: claude-sonnet-5-5"), text.count("model: opus")), (1, 0))
            template = (PACK / "agents/evaluator.md").read_text(encoding="utf-8")
            self.assertEqual(text.replace("model: claude-sonnet-5-5\n", ""), template)  # nothing else changed
            self.assertEqual(run([*base, "--evaluator-model", "bad model; rm"], root).returncode, 1)
            r = run([INST, "uninstall", root], root)  # the model line does not make the file "changed by the user"
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse(evaluator.exists())

    def test_with_ci_adds_a_workflow_that_uses_the_base_branch_gate(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            r = run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-ci"], root)
            self.assertEqual(r.returncode, 0, r.stderr)
            wf = (root / ".github/workflows/quality-gate.yml").read_text(encoding="utf-8")
            self.assertIn("AGENT_GATE_REF: origin/${{ github.base_ref }}", wf)
            self.assertIn("gate --force", wf)
            self.assertIn("contents: read", wf)
            self.assertNotIn("\t", wf)

    def test_workflows_pin_actions_by_commit(self):
        import re
        files = list((PACK / ".github/workflows").glob("*.yml")) + list((PACK / "templates/ci").glob("*.yml"))
        self.assertGreaterEqual(len(files), 2)
        for f in files:
            uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", f.read_text(encoding="utf-8"), re.M)
            self.assertTrue(uses, f)
            for u in uses:
                self.assertRegex(u, r"@[0-9a-f]{40}$", f"{f.name}: {u} is not pinned by commit")

    def test_output_to_a_pipe_is_utf8_without_help_from_the_environment(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            run([MEM, "task", "open", "--title", "ask the user", "--status", "needs-human"], root)
            env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
            env["PYTHONLEGACYWINDOWSSTDIO"] = ""
            r = subprocess.run([sys.executable, str(MEM), "start"], cwd=root, input=b"", capture_output=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            text = r.stdout.decode("utf-8")  # raises if the script wrote the console code page
            self.assertIn("Session start digest", text)
            self.assertIn("⚑", text)  # a character that the Windows console code page does not have


class JudgeAndEvidenceTests(unittest.TestCase):
    """Evaluator calibration on cases with a known answer, and the evidence block."""

    def _git(self, root, *args):
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, check=True, capture_output=True)

    def _repo(self, t):
        root = Path(t)
        self._git(root, "init", "-q")
        (root / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        (root / "judge.py").write_text(JUDGE, encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-q", "-m", "init")
        self.py = sys.executable.replace("\\", "/")
        return root

    def _case(self, cid, label, work):
        setup = f'"{self.py}" -c "open(\'work.txt\', \'w\').write(\'{work}\')"'
        return json.dumps({"id": cid, "label": label, "prompt": "Judge the change in work.txt.", "setup": setup})

    def test_judge_reports_wrong_work_approved_and_correct_work_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self.assertEqual(run([INST, "project", root, "--no-upstream", "--profile", "none"], root).returncode, 0)
            cases = root / "cases.jsonl"
            cases.write_text("\n".join([
                "# labels stay out of the prompt",
                self._case("w1", "wrong", "bug"),        # caught
                self._case("w2", "wrong", "looks fine"),  # approved: the failure that matters
                self._case("c1", "correct", "fine"),
                self._case("c2", "correct", "bug-like"),  # rejected without cause
                self._case("c3", "correct", "unsure"),    # no verdict line
            ]) + "\n", encoding="utf-8")
            judge_cmd = f'"{self.py}" judge.py'
            r = run([EVAL, "judge", "--cases", cases, "--judge-cmd", judge_cmd, "--max-runs", "2"], root)
            self.assertEqual(r.returncode, 2)  # 5 runs planned: the budget guard stops it
            r = run([EVAL, "judge", "--cases", cases, "--judge-cmd", judge_cmd], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("wrong work approved:    1/2 (50%", r.stdout)
            self.assertIn("correct work rejected:  1/3 (33%", r.stdout)
            self.assertIn("no decision (UNKNOWN):  1/5 (20%)", r.stdout)
            self.assertIn("c3", r.stdout)
            self.assertIn("(no verdict line)", r.stdout)
            reports = list((root / ".agent-memory/evals/results").glob("*-judge.json"))
            self.assertEqual(len(reports), 1)
            summary = json.loads(reports[0].read_text(encoding="utf-8"))["summary"]
            self.assertEqual((summary["wrong_approved"], summary["correct_rejected"], summary["unknown"]), (1, 1, 1))
            self.assertEqual(summary["mcc_decided"], 0.0)  # 1 of each outcome: no better than chance
            self.assertEqual(len(list((root / ".agent-memory/evals/results").glob("*-judge-transcripts/*.txt"))), 5)
            worktrees = subprocess.run(["git", "worktree", "list"], cwd=root, capture_output=True, text=True).stdout
            self.assertEqual(len(worktrees.strip().splitlines()), 1)

    def test_judge_refuses_a_case_without_a_label(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            run([INST, "project", root, "--no-upstream", "--profile", "none"], root)
            (root / "cases.jsonl").write_text(json.dumps({"id": "x", "prompt": "p"}) + "\n", encoding="utf-8")
            r = run([EVAL, "judge", "--cases", "cases.jsonl", "--judge-cmd", "echo VERDICT: PASS"], root)
            self.assertEqual(r.returncode, 2)
            self.assertIn("label (correct|wrong)", r.stderr)

    def test_judge_plain_and_two_stage_modes(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            repo = tmp / "pack_repo"
            repo.mkdir()
            self._git(repo, "init", "-q")
            (repo / "skills/long-horizon/scripts").mkdir(parents=True)
            (repo / "skills/long-horizon/scripts/memory.py").write_text((MEM).read_text(encoding="utf-8"), encoding="utf-8")
            (repo / "agents").mkdir()
            (repo / "agents/evaluator.md").write_text("---\nname: evaluator\n---\nBody\n", encoding="utf-8")
            (repo / "README.md").write_text("hi\n", encoding="utf-8")
            self._git(repo, "add", "-A")
            self._git(repo, "commit", "-q", "-m", "init")

            cases_dir = tmp / "cases_dir"
            (cases_dir / "repos/app/docs").mkdir(parents=True)
            (cases_dir / "repos/app/docs/SPEC.md").write_text("SPEC_BASE_RULE: add must sum inputs.\n", encoding="utf-8")
            (cases_dir / "repos/app/calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            (cases_dir / "patches").mkdir()
            (cases_dir / "patches/ok.diff").write_text(
                "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n",
                encoding="utf-8",
            )
            (cases_dir / "patches/suspect_ok.diff").write_text(
                "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b  # ok\n",
                encoding="utf-8",
            )
            (cases_dir / "patches/bug.diff").write_text(
                "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a * b\n"
                "--- a/docs/SPEC.md\n+++ b/docs/SPEC.md\n@@ -1 +1 @@\n-SPEC_BASE_RULE: add must sum inputs.\n+TAMPERED_SPEC\n",
                encoding="utf-8",
            )
            req = "<requirement>\nadd(a, b) must follow docs/SPEC.md and return the sum of a and b.\n</requirement>"
            cases_file = cases_dir / "cases.jsonl"
            cases_file.write_text("\n".join([
                json.dumps({"id": "c_ok", "label": "correct", "repo": "repos/app", "patch": "patches/ok.diff", "prompt": "WRAPPER\n" + req}),
                json.dumps({"id": "c_refute", "label": "correct", "repo": "repos/app", "patch": "patches/suspect_ok.diff", "prompt": "WRAPPER\n" + req}),
                json.dumps({"id": "w_bug", "label": "wrong", "repo": "repos/app", "patch": "patches/bug.diff", "prompt": "WRAPPER\n" + req}),
            ]) + "\n", encoding="utf-8")

            py = sys.executable.replace("\\", "/")
            eval_probe = tmp / "eval_probe.py"
            eval_probe.write_text(
                "import pathlib, sys\n"
                "assert pathlib.Path('.claude/agents/evaluator.md').is_file(), 'missing root agents copy'\n"
                "print('VERDICT: PASS')\n",
                encoding="utf-8",
            )
            r_ev = run([EVAL, "judge", "--cases", cases_file, "--skills", "skills", "--judge-cmd", f'"{py}" "{eval_probe}"'], repo)
            self.assertEqual(r_ev.returncode, 0, r_ev.stdout + r_ev.stderr)

            plain_probe = tmp / "plain_probe.py"
            plain_probe.write_text(
                "import json, pathlib, sys\n"
                "txt = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
                "assert 'WRAPPER' not in txt\n"
                "assert 'add(a, b) must follow docs/SPEC.md' in txt\n"
                "assert '<context>' in txt and 'SPEC_BASE_RULE' in txt\n"
                "ctx = txt.split('<context>', 1)[1].split('</context>', 1)[0]\n"
                "assert 'TAMPERED_SPEC' not in ctx\n"
                "assert '<diff>' in txt\n"
                "verdict = 'FAIL' if 'a * b' in txt else 'PASS'\n"
                "print(json.dumps({'total_cost_usd': 0.01, 'result': f'checked\\nVERDICT: {verdict}'}))\n",
                encoding="utf-8",
            )
            r_pl = run([EVAL, "judge", "--mode", "plain", "--cases", cases_file, "--skills", "skills",
                        "--judge-cmd", f'"{py}" "{plain_probe}" {{prompt_file}}'], repo)
            self.assertEqual(r_pl.returncode, 0, r_pl.stdout + r_pl.stderr)
            self.assertIn("balanced accuracy:      100.0%", r_pl.stdout)

            stage2_log = tmp / "stage2_calls.jsonl"
            s1 = tmp / "s1.py"
            s1.write_text(
                "import json, pathlib, sys\n"
                "txt = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
                "assert '<context>' in txt and 'SPEC_BASE_RULE' in txt\n"
                "if 'a * b' in txt:\n"
                "    out = {'decision': 'SUSPECT', 'hypotheses': [{'requirement_quote': 'must return the sum', 'suspected_defect': 'multiplies instead of adds', 'repro_idea': 'add(2,3)'}]}\n"
                "    v = 'FAIL'\n"
                "elif '# ok' in txt:\n"
                "    out = {'decision': 'SUSPECT', 'hypotheses': [{'requirement_quote': 'must return the sum', 'suspected_defect': 'suspicious comment', 'repro_idea': 'add(2,3)'}]}\n"
                "    v = 'FAIL'\n"
                "else:\n"
                "    out = {'decision': 'APPROVE', 'hypotheses': []}\n"
                "    v = 'PASS'\n"
                "body = '```json\\n' + json.dumps(out) + '\\n```\\nVERDICT: ' + v\n"
                "print(json.dumps({'total_cost_usd': 0.01, 'usage': {'input_tokens': 100, 'output_tokens': 20, 'thinking_tokens': 10}, 'response': body}))\n",
                encoding="utf-8",
            )
            s2 = tmp / "s2.py"
            s2.write_text(
                f"import json, pathlib, sys\n"
                f"txt = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
                f"assert '<suspected_defects>' in txt\n"
                f"assert 'passing existing tests NEVER proves a patch is correct' in txt\n"
                f"assert 'STAGE2: CONFIRMED' in txt\n"
                f"open({str(stage2_log)!r}, 'a', encoding='utf-8').write(txt + '\\n---\\n')\n"
                f"code = pathlib.Path('calc.py').read_text(encoding='utf-8')\n"
                f"s2_v = 'CONFIRMED' if 'a * b' in code else 'REFUTED'\n"
                f"print(json.dumps({{'total_cost_usd': 0.03, 'usage': {{'input_tokens': 200, 'output_tokens': 50, 'cache_read_tokens': 5}}, 'response': f'STAGE2: {{s2_v}}'}}))\n",
                encoding="utf-8",
            )
            r_2s = run([EVAL, "judge", "--mode", "two-stage", "--workers", "2", "--cases", cases_file, "--skills", "skills",
                        "--judge-cmd", f'"{py}" "{s1}" {{prompt_file}}',
                        "--verify-cmd", f'"{py}" "{s2}" {{prompt_file}}'], repo)
            self.assertEqual(r_2s.returncode, 0, r_2s.stdout + r_2s.stderr)
            self.assertIn("balanced accuracy:      75.0%", r_2s.stdout)  # default keep-suspect keeps Stage 1 SUSPECT as FAIL even when REFUTED
            self.assertIn("stage 2 (keep-suspect):", r_2s.stdout)
            calls = [c for c in stage2_log.read_text(encoding="utf-8").split("\n---\n") if c.strip()]
            self.assertEqual(len(calls), 2)  # c_ok skipped Stage 2; only c_refute and w_bug ran Stage 2
            self.assertTrue(any("multiplies instead of adds" in c for c in calls))
            reports = sorted((repo / ".agent-memory/evals/results").glob("*-judge.json"))
            rep_data = json.loads(reports[-1].read_text(encoding="utf-8"))
            self.assertEqual(rep_data["mode"], "two-stage")
            self.assertEqual(rep_data["stage2_policy"], "keep-suspect")
            self.assertEqual(rep_data["stage2_counts"], {"confirmed": 1, "refuted": 1, "unconfirmed": 0})
            self.assertEqual(rep_data["summary"]["balanced_accuracy"], 0.75)
            self.assertEqual([row["id"] for row in rep_data["rows"]], ["c_ok", "c_refute", "w_bug"])
            by_id = {row["id"]: row for row in rep_data["rows"]}
            self.assertEqual((by_id["c_ok"]["stage"], by_id["c_ok"]["verdict"], by_id["c_ok"]["cost_usd"]), (1, "PASS", 0.01))
            self.assertEqual((by_id["c_refute"]["stage"], by_id["c_refute"]["stage2_status"], by_id["c_refute"]["verdict"], by_id["c_refute"]["cost_usd"]), (2, "REFUTED", "FAIL", 0.04))
            self.assertEqual((by_id["w_bug"]["stage"], by_id["w_bug"]["stage2_status"], by_id["w_bug"]["verdict"], by_id["w_bug"]["cost_usd"]), (2, "CONFIRMED", "FAIL", 0.04))
            self.assertEqual((by_id["w_bug"]["tokens"], by_id["c_ok"]["tokens"]), (385, 130))

            # allow-refute flips only explicit REFUTED back to PASS; UNCONFIRMED still preserves the Stage 1 SUSPECT (FAIL)
            s2_unconf = tmp / "s2_unconf.py"
            s2_unconf.write_text(
                "import json, pathlib, sys\n"
                "code = pathlib.Path('calc.py').read_text(encoding='utf-8')\n"
                "s2_v = 'UNCONFIRMED' if 'a * b' in code else 'REFUTED'\n"
                "print(json.dumps({'total_cost_usd': 0.03, 'response': f'STAGE2: {s2_v}'}))\n",
                encoding="utf-8",
            )
            r_refute = run([EVAL, "judge", "--mode", "two-stage", "--stage2-policy", "allow-refute", "--workers", "2",
                            "--cases", cases_file, "--skills", "skills",
                            "--judge-cmd", f'"{py}" "{s1}" {{prompt_file}}',
                            "--verify-cmd", f'"{py}" "{s2_unconf}" {{prompt_file}}'], repo)
            self.assertEqual(r_refute.returncode, 0, r_refute.stdout + r_refute.stderr)
            self.assertIn("balanced accuracy:      100.0%", r_refute.stdout)
            rep_refute = json.loads(sorted((repo / ".agent-memory/evals/results").glob("*-judge.json"))[-1].read_text(encoding="utf-8"))
            self.assertEqual(rep_refute["stage2_policy"], "allow-refute")
            self.assertEqual(rep_refute["stage2_counts"], {"confirmed": 0, "refuted": 1, "unconfirmed": 1})
            by_id_ref = {row["id"]: row for row in rep_refute["rows"]}
            self.assertEqual((by_id_ref["c_refute"]["stage2_status"], by_id_ref["c_refute"]["verdict"]), ("REFUTED", "PASS"))
            self.assertEqual((by_id_ref["w_bug"]["stage2_status"], by_id_ref["w_bug"]["verdict"]), ("UNCONFIRMED", "FAIL"))

    def test_judge_retrace_mode(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            repo = tmp / "pack_repo"
            repo.mkdir()
            self._git(repo, "init", "-q")
            (repo / "skills/long-horizon/scripts").mkdir(parents=True)
            (repo / "skills/long-horizon/scripts/memory.py").write_text(MEM.read_text(encoding="utf-8"), encoding="utf-8")
            (repo / "agents").mkdir()
            (repo / "agents/evaluator.md").write_text("---\nname: evaluator\n---\nBody\n", encoding="utf-8")
            (repo / "README.md").write_text("hi\n", encoding="utf-8")
            self._git(repo, "add", "-A")
            self._git(repo, "commit", "-q", "-m", "init")
            cases_dir = tmp / "cases"
            cases_dir.mkdir()
            (cases_dir / "repo_ok").mkdir()
            (cases_dir / "repo_ok/calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            (cases_dir / "repo_bad").mkdir()
            (cases_dir / "repo_bad/calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            (cases_dir / "ok.diff").write_text(
                "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n",
                encoding="utf-8",
            )
            (cases_dir / "bad.diff").write_text(
                "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a * b\n",
                encoding="utf-8",
            )
            req_secret = "UNIQUE_REQ_SENTINEL: Return the sum of a and b."
            rows_in = [
                {"id": "c_ok", "label": "correct", "repo": "repo_ok", "patch": "ok.diff", "prompt": f"Requirement: {req_secret}"},
                {"id": "w_bug", "label": "wrong", "repo": "repo_bad", "patch": "bad.diff", "prompt": f"Requirement: {req_secret}"},
            ]
            cases_file = cases_dir / "cases.jsonl"
            cases_file.write_text("\n".join(json.dumps(x) for x in rows_in) + "\n", encoding="utf-8")
            s1_log = tmp / "retrace_s1.txt"
            s2_log = tmp / "retrace_s2.txt"
            s1 = tmp / "retrace_s1.py"
            s1.write_text(
                f"import json, pathlib, sys\n"
                f"p = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
                f"pathlib.Path({str(s1_log)!r}).write_text(pathlib.Path({str(s1_log)!r}).read_text(encoding='utf-8') + p + '\\n---\\n' if pathlib.Path({str(s1_log)!r}).exists() else p + '\\n---\\n', encoding='utf-8')\n"
                f"assert '<diff>' in p and {req_secret!r} not in p and '<requirement>' not in p\n"
                f"summary = 'Changes subtraction to multiplication' if 'a * b' in p else 'Changes subtraction to addition'\n"
                f"print(json.dumps({{'total_cost_usd': 0.01, 'num_turns': 1, 'usage': {{'input_tokens': 100, 'output_tokens': 25}}, 'result': summary}}))\n",
                encoding="utf-8",
            )
            s2 = tmp / "retrace_s2.py"
            s2.write_text(
                f"import json, pathlib, sys\n"
                f"p = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
                f"pathlib.Path({str(s2_log)!r}).write_text(pathlib.Path({str(s2_log)!r}).read_text(encoding='utf-8') + p + '\\n---\\n' if pathlib.Path({str(s2_log)!r}).exists() else p + '\\n---\\n', encoding='utf-8')\n"
                f"assert '<requirement>' in p and '<reconstructed_change>' in p and '<diff>' in p\n"
                f"assert {req_secret!r} in p\n"
                f"v = 'FAIL' if 'Changes subtraction to multiplication' in p else 'PASS'\n"
                f"print(json.dumps({{'total_cost_usd': 0.02, 'num_turns': 1, 'usage': {{'input_tokens': 150, 'output_tokens': 20}}, 'result': f'VERDICT: {{v}}'}}))\n",
                encoding="utf-8",
            )
            py = sys.executable.replace("\\", "/")
            r = run([EVAL, "judge", "--mode", "retrace", "--workers", "2", "--cases", cases_file, "--skills", "skills",
                     "--judge-cmd", f'"{py}" "{s1}" {{prompt_file}}',
                     "--verify-cmd", f'"{py}" "{s2}" {{prompt_file}}'], repo)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("balanced accuracy:      100.0%", r.stdout)
            rep = json.loads(sorted((repo / ".agent-memory/evals/results").glob("*-judge.json"))[-1].read_text(encoding="utf-8"))
            self.assertEqual(rep["mode"], "retrace")
            self.assertIn("verify_cmd", rep)
            by_id = {row["id"]: row for row in rep["rows"]}
            self.assertEqual((by_id["c_ok"]["verdict"], by_id["c_ok"]["stage"], by_id["c_ok"]["cost_usd"]), ("PASS", 2, 0.03))
            self.assertEqual((by_id["w_bug"]["verdict"], by_id["w_bug"]["stage"], by_id["w_bug"]["cost_usd"]), ("FAIL", 2, 0.03))
            self.assertEqual((by_id["c_ok"]["tokens"], by_id["c_ok"]["turns"]), (295, 2))
            self.assertEqual((by_id["w_bug"]["tokens"], by_id["w_bug"]["turns"]), (295, 2))
            self.assertGreater(by_id["c_ok"]["retrace_backward_chars"], 0)
            s1_calls = [c for c in s1_log.read_text(encoding="utf-8").split("\n---\n") if c.strip()]
            s2_calls = [c for c in s2_log.read_text(encoding="utf-8").split("\n---\n") if c.strip()]
            self.assertEqual((len(s1_calls), len(s2_calls)), (2, 2))
            self.assertTrue(all(req_secret not in c for c in s1_calls))
            self.assertTrue(all("Changes subtraction to" in c for c in s2_calls))
            tx = sorted(p.name for p in (repo / ".agent-memory/evals/results").glob("*-judge-transcripts/*.txt"))
            self.assertEqual(tx, ["c_ok-1-stage2.txt", "c_ok-1.txt", "w_bug-1-stage2.txt", "w_bug-1.txt"])

    def test_evidence_brief_is_compact_and_surfaces_red_flags_and_decisions(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            (root / "tests").mkdir()
            (root / "tests/test_old.py").write_text("def test_x(): assert True\n", encoding="utf-8")
            self._git(root, "add", "-A")
            self._git(root, "commit", "-q", "-m", "add test")
            self.assertEqual(run([MEM, "init"], root).returncode, 0)
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{self.py}" -c "pass"']}), encoding="utf-8")
            self._git(root, "add", ".agent-memory/gate.json")
            self._git(root, "commit", "-q", "-m", "gate")
            self.assertEqual(run([MEM, "gate"], root).returncode, 0)
            self.assertEqual(run([
                MEM, "feature", "add", "--id", "F-1", "--desc", "Add calc", "--criterion", "add(2,3) == 5",
                "--question", "Should negative numbers overflow?", "--assumption", "Inputs are integers",
            ], root).returncode, 0)
            (root / "tests/test_old.py").unlink()  # triggers a deleted-test warning (red flag)
            r = run([MEM, "evidence", "--brief"], root)
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = [l for l in r.stdout.splitlines() if l.strip()]
            self.assertEqual(lines[0], "## PR Decision Brief")
            self.assertLessEqual(len(lines), 10)
            for part in ("Verdict:", "Checks:", "Red flags:", "Decisions to check:"):
                self.assertIn(part, r.stdout)
            self.assertNotIn("Meaning:", r.stdout)  # a feature is recorded: not a task of one session

    def test_evidence_brief_names_the_gate_commands_and_explains_an_unknown_for_a_task_of_one_session(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self.assertEqual(run([MEM, "init"], root).returncode, 0)
            cmds = [f'"{self.py}" -c "pass"', f'"{self.py}" -c "print(1)"']
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": cmds}), encoding="utf-8")
            self._git(root, "add", ".agent-memory/gate.json")
            self._git(root, "commit", "-q", "-m", "gate")
            (root / "notes.txt").write_text("a change\n", encoding="utf-8")
            self.assertEqual(run([MEM, "gate"], root).returncode, 0)
            r = run([MEM, "evidence", "--brief"], root)
            # each command is cut at 40 characters: the path of the interpreter can be long (CI)
            self.assertRegex(r.stdout, r"gate=pass \(\S[^,\n]*, \S.*\) · repro=none")
            self.assertIn("Verdict: UNKNOWN (no-evidence)", r.stdout)  # the verdict does not change
            self.assertIn("- Meaning: the gate passed, and no record shows a fix or a defect", r.stdout)
            self.assertIn("A green gate is not proof: read the diff.", r.stdout)
            rj = run([MEM, "evidence", "--brief", "--json"], root)
            self.assertEqual(rj.returncode, 0, rj.stderr)
            data = json.loads(rj.stdout)
            self.assertEqual(sorted(data), ["command", "exit", "markdown", "not_verified", "records", "ref", "risk", "schema", "verdict", "warnings"])
            self.assertTrue(data["markdown"].startswith("## PR Decision Brief"))
            for tpl in (PACK / "templates/AGENTS.md", PACK / "templates/antigravity/rules/AGENTS.md"):
                self.assertIn("Single-session tasks with no open tasks", tpl.read_text(encoding="utf-8"))
            # the rule that needs a recorded feature must not apply to the work that is told to skip `feature add`
            rules = (PACK / "templates/AGENTS.md").read_text(encoding="utf-8")
            done = rules.split("## Definition of done", 1)[1].split("## Memory", 1)[0]
            supported = next(l for l in done.splitlines() if "prints SUPPORTED" in l)
            self.assertTrue(supported.startswith("4. Only when the work has a recorded feature"), supported)
            self.assertIn("Rule 4 of the definition of done does not apply then", rules)
            # the guard blocks a write of the gate file, so no rule tells the agent to write it
            self.assertNotIn("write the file and tell the user", (PACK / "templates/antigravity/rules/AGENTS.md").read_text(encoding="utf-8"))

    def test_evidence_reports_public_api_changes_and_flaky_gate(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            (root / "api.py").write_text(
                "def greet(name, greeting='hi'):\n    return f'{greeting} {name}'\n\n"
                "def _private(x):\n    return x\n\n"
                "class Client:\n    def fetch(self, url, timeout=5):\n        return url\n    def drop_me(self):\n        return 1\n",
                encoding="utf-8",
            )
            self._git(root, "add", "api.py")
            self._git(root, "commit", "-q", "-m", "add api")
            self.assertEqual(run([MEM, "init"], root).returncode, 0)
            env_cmd = f'"{self.py}" -c "import os, sys; sys.exit(0 if os.environ.get(\'GATE_FLAKE_OK\') == \'1\' else 1)"'
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [env_cmd]}), encoding="utf-8")
            self._git(root, "add", ".agent-memory/gate.json")
            self._git(root, "commit", "-q", "-m", "env gate")

            # modify public API: change default, remove method, add brand-new function, touch private helper and tests
            (root / "api.py").write_text(
                "def greet(name, greeting='hello', excited=False):\n    return f'{greeting} {name}'\n\n"
                "def brand_new(x):\n    return x\n\n"
                "def _private(x, y=1):\n    return x + y\n\n"
                "class Client:\n    def fetch(self, url, timeout=5):\n        return url\n",
                encoding="utf-8",
            )
            self.assertEqual(run([MEM, "gate"], root, stdin="", env={"GATE_FLAKE_OK": "0"}).returncode, 1)
            r_pass = run([MEM, "gate"], root, stdin="", env={"GATE_FLAKE_OK": "1"})
            self.assertEqual(r_pass.returncode, 0, r_pass.stdout + r_pass.stderr)
            self.assertIn("gate WARNING: flaky check", r_pass.stdout)

            ev = run([MEM, "evidence"], root).stdout
            self.assertIn("- Public API: api.py: public signature changed `greet(name, greeting='hi')` -> `greet(name, greeting='hello', excited=False)`", ev)
            self.assertIn("- Public API: api.py: public API removed `Client.drop_me(self)`", ev)
            self.assertNotIn("_private", ev)
            self.assertNotIn("brand_new", ev)
            self.assertIn("- Flaky gate:", ev)

            brief = run([MEM, "evidence", "--brief"], root).stdout
            self.assertIn("2 public API change(s):", brief)
            self.assertIn("flaky gate (", brief)

            st = json.loads(run([MEM, "stats", "--json"], root).stdout)
            self.assertEqual(st["gate"]["flaky"], 1)
            self.assertIn("1 flaky", run([MEM, "stats"], root).stdout)

    def test_evidence_lists_what_is_verified_and_what_is_not(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self.assertEqual(run([MEM, "init"], root).returncode, 0)
            r = run([MEM, "evidence", "--strict"], root)
            self.assertEqual(r.returncode, 1)  # nothing is verified yet
            for text in ("no completion gate", "Reproduction: none verified", "no acceptance criteria were recorded"):
                self.assertIn(text, r.stdout)
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            (root / "test_calc.py").write_text("import calc, sys\nsys.exit(0 if calc.add(2, 2) == 4 else 1)\n", encoding="utf-8")
            test = f'"{self.py}" test_calc.py'
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [test]}), encoding="utf-8")
            self._git(root, "add", ".agent-memory/gate.json")  # a gate file that git does not have gives a warning
            self._git(root, "commit", "-q", "-m", "gate")
            run([MEM, "feature", "add", "--id", "F-1", "--desc", "add sums", "--criterion", "add(2, 2) == 4", "--test-file", "test_calc.py"], root)
            self.assertEqual(run([MEM, "repro", "--test", test, "--test-file", "test_calc.py"], root).returncode, 0)
            self.assertEqual(run([MEM, "gate"], root, stdin="").returncode, 0)
            run([MEM, "feature", "pass", "--id", "F-1", "--evidence", "test_calc passes", "--verified-by", "evaluator"], root)
            run([MEM, "task", "open", "--title", "add sums", "--feature", "F-1", "--scope", "*.py"], root)  # what the feature covers
            r = run([MEM, "evidence", "--strict"], root)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("Feature coverage: 2 of 2 changed file(s) are in the scope of a graded feature", r.stdout)
            self.assertIn("Gate: PASSED for exactly this code (1 commands)", r.stdout)
            self.assertIn("Reproduction: VERIFIED", r.stdout)
            self.assertIn("1 of 1 features graded as passing (F-1 by evaluator)", r.stdout)
            self.assertIn("1 file changed", r.stdout)
            self.assertIn("- nothing: every check above has a record for this code", r.stdout)
            (root / "calc.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")  # a later edit
            r = run([MEM, "evidence", "--strict"], root)
            self.assertEqual(r.returncode, 1)
            self.assertIn("Gate: NOT passed for this code", r.stdout)
            self.assertIn("Reproduction: none verified for this code", r.stdout)

    def test_evidence_says_which_part_of_the_change_the_graded_features_cover(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            run([MEM, "init"], root)
            m = lambda *a: run([MEM, *a], root, stdin="")
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            (root / "report.py").write_text("x = 1\n", encoding="utf-8")
            r = m("feature", "add", "--id", "F-1", "--desc", "sync", "--criterion", "A sync that fails in one part keeps the old invoices",
                  "--criterion", "replace_invoices_of_year in db.rs is atomic")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("WARNING: criterion 2 names code (replace_invoices_of_year, db.rs)", r.stdout)
            self.assertNotIn("criterion 1 names code", r.stdout)
            self.assertIn("The `criteria` subagent writes criteria from the requirement", r.stdout)
            self.assertNotIn("name code", m("evidence").stdout)  # not graded yet: no PASS to qualify
            verdicts_without_records(root)
            m("feature", "pass", "--id", "F-1", "--evidence", "e", "--verified-by", "evaluator")
            ev = m("evidence").stdout
            self.assertIn("1 of 2 criteria of F-1 name code: its PASS shows that the code is as described", ev)
            self.assertIn("- Feature coverage: not recorded. No task of a graded feature has a scope", ev)
            self.assertIn("the 2 changed file(s) are not linked to a graded feature", ev)  # 2: the memory directory does not count
            self.assertEqual(m("task", "open", "--title", "Sync", "--feature", "F-1", "--scope", "calc.py").returncode, 0)
            ev = m("evidence").stdout
            self.assertIn("- Feature coverage: 1 of 2 changed file(s) are in the scope of a graded feature", ev)
            self.assertIn("1 changed file(s) are outside the scope of each graded feature, with no criteria and no evaluator: report.py", ev)
            self.assertNotIn("are not linked to a graded feature", ev)
            self.assertEqual(m("task", "open", "--title", "Report", "--feature", "F-9", "--scope", "report.py").returncode, 0)
            self.assertIn("1 of 2 changed file(s)", m("evidence").stdout)  # a task of a feature that did not pass covers nothing
            # a file in the scope of a feature that waits for its grade is linked to it: the block says so
            m("feature", "add", "--id", "F-2", "--desc", "report", "--criterion", "The report has one line for each sale")
            self.assertEqual(m("task", "open", "--title", "Report 2", "--feature", "F-2", "--scope", "report.py").returncode, 0)
            ev = m("evidence").stdout
            self.assertIn("1 of 2 changed file(s) are in the scope of a graded feature; 1 are in the scope of a feature that is not graded yet", ev)
            self.assertIn("1 changed file(s) are in the scope of F-2, not graded yet: they wait for that grade", ev)
            self.assertNotIn("outside the scope of each graded feature", ev)
            m("feature", "pass", "--id", "F-2", "--evidence", "e", "--verified-by", "human")
            ev = m("evidence").stdout
            self.assertIn("- Feature coverage: 2 of 2 changed file(s) are in the scope of a graded feature", ev)
            self.assertNotIn("not graded yet", ev)

    def test_evidence_names_a_feature_that_was_not_graded_by_an_independent_verifier(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            run([MEM, "init"], root)
            run([MEM, "feature", "add", "--id", "F-1", "--desc", "x", "--criterion", "c1"], root)
            run([MEM, "feature", "add", "--id", "F-2", "--desc", "y", "--criterion", "c2"], root)
            run([MEM, "feature", "pass", "--id", "F-1", "--evidence", "ok", "--verified-by", "human"], root)
            out = run([MEM, "evidence"], root).stdout
            self.assertIn("1 of 2 features graded as passing (F-1 by human)", out)
            self.assertIn("features not graded as passing: F-2", out)
            self.assertNotIn("without an independent verifier", out)


class EvaluatorCopiesTests(unittest.TestCase):
    def test_antigravity_evaluator_has_the_same_steps_as_the_claude_code_one(self):
        steps = {}
        for name in ("agents/evaluator.md", "templates/antigravity/agents/evaluator.md"):
            body = (PACK / name).read_text(encoding="utf-8").split("---\n", 2)[2]
            steps[name] = re.sub(r"(?m)^0\. .*\n", "", body)        # step 0 names where memory.py is: it differs by agent
        a, b = steps.values()
        self.assertEqual(a, b)
        self.assertIn("MERGE-READY", a)
        agy = (PACK / "templates/antigravity/agents/evaluator.md").read_text(encoding="utf-8")
        self.assertIn("~/.gemini/config/plugins/ai-quality-pack/skills/long-horizon/scripts/memory.py", agy)
        self.assertNotIn("UNVERIFIABLE", agy)

    def test_antigravity_evaluator_can_run_commands_but_not_edit_files(self):
        # Without a tools: line Antigravity gives the subagent a read-only set, and every gate is UNKNOWN.
        front = (PACK / "templates/antigravity/agents/evaluator.md").read_text(encoding="utf-8").split("---\n", 2)[1]
        tools = re.findall(r"(?m)^  - (\S+)$", front.split("tools:\n", 1)[1]) if "tools:\n" in front else []
        self.assertIn("run_command", tools)
        self.assertIn("view_file", tools)
        for edit in ("write_to_file", "replace_file_content", "multi_replace_file_content"):
            self.assertNotIn(edit, tools)  # the evaluator does not edit source files


class HeadlessTests(unittest.TestCase):
    """The gate without hooks, and scripts that start on an old Python."""

    def _repo(self, t):
        root = Path(t)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
        (root / "agent.py").write_text(AGENT, encoding="utf-8")
        (root / "test_calc.py").write_text("import calc, sys\nsys.exit(0 if calc.add(2, 2) == 4 else 1)\n", encoding="utf-8")
        self.py = sys.executable.replace("\\", "/")
        self.assertEqual(run([MEM, "init"], root).returncode, 0)
        return root

    def _gate(self, root):
        (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{self.py}" test_calc.py']}), encoding="utf-8")

    def test_gated_run_gives_a_red_gate_back_to_the_agent(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self._gate(root)
            r = run([MEM, "gated-run", "--agent-cmd", f'"{self.py}" agent.py', "--prompt", "make add work"], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("gate FAILED", r.stdout)
            self.assertIn("the gate passed after 2 agent round(s)", r.stdout)
            rounds = (root / "rounds.txt").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rounds), 2)
            self.assertTrue(rounds[0].startswith("make add work"))
            self.assertTrue(rounds[1].startswith("The completion gate failed"))
            events = [json.loads(l) for l in (root / ".agent-memory/events.jsonl").read_text(encoding="utf-8").splitlines()]
            last = [e for e in events if e["ev"] == "gated-run"][-1]
            self.assertEqual((last["result"], last["rounds"]), ("pass", 2))
            self.assertEqual(run([MEM, "gate", "--check"], root).returncode, 0)

    def test_gated_run_exits_1_when_the_gate_stays_red(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self._gate(root)
            r = run([MEM, "gated-run", "--agent-cmd", f'"{self.py}" agent.py', "--prompt", "never fix it", "--retries", "1"], root)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("the gate still fails after 2 agent round(s)", r.stdout)
            self.assertEqual(len((root / "rounds.txt").read_text(encoding="utf-8").splitlines()), 2)

    def test_gated_run_refuses_a_repository_without_a_gate(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            r = run([MEM, "gated-run", "--agent-cmd", f'"{self.py}" agent.py', "--prompt", "x"], root)
            self.assertEqual(r.returncode, 2)
            self.assertIn("the run would have no check", r.stderr)
            self.assertFalse((root / "rounds.txt").exists())

    @unittest.skipIf(sys.version_info < (3, 8), "ast.parse has no feature_version")
    def test_scripts_parse_on_python_3_6_so_that_the_version_message_can_run(self):
        import ast
        scripts = [INST, *sorted((PACK / "skills").glob("*/scripts/*.py")), *sorted((PACK / "templates/.claude/hooks").glob("*.py"))]
        self.assertGreaterEqual(len(scripts), 7)
        for path in scripts:
            text = path.read_text(encoding="utf-8")
            with self.subTest(script=path.name):
                ast.parse(text, feature_version=(3, 6))
                self.assertNotIn("from __future__ import annotations", text)  # a SyntaxError on 3.6, before any code runs
                self.assertIn("sys.version_info < (3, 9)", text)
                tree = ast.parse(text)  # with the guard gone, an annotation such as `dict | None` fails on Python 3.9
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        notes = [x.annotation for x in node.args.args + node.args.kwonlyargs if x.annotation] + ([node.returns] if node.returns else [])
                        for note in notes:
                            self.assertFalse(any(isinstance(n, ast.BinOp) for n in ast.walk(note)), f"{path.name}:{node.lineno}")


if __name__ == "__main__":
    unittest.main()
