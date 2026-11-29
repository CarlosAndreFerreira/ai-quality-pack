"""Tests of the AI Quality Pack: draft pull requests, triage and the factory report."""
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

from support import FAKE_GH, INST, MEM, PACK, run  # noqa: E402


class PullRequestTests(unittest.TestCase):
    """Risk label and cost in the evidence block; a draft pull request only after a green gate; the issue workflow."""

    def _git(self, root, *args):
        r = subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def _repo(self, t, good=True):
        """A clone with a remote, a committed gate on main, and one commit of work on the branch agent/issue-12."""
        base, tools = Path(t), Path(t) / "tools"
        tools.mkdir()
        (tools / "gh.py").write_text(FAKE_GH, encoding="utf-8")
        (tools / "open_prs.json").write_text("[]", encoding="utf-8")
        self._git(base, "init", "-q", "--bare", "remote.git")
        root = base / "work"
        root.mkdir()
        self._git(root, "init", "-q", "-b", "main")
        self.py = sys.executable.replace("\\", "/")
        (root / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        (root / "test_calc.py").write_text("import calc, sys\nsys.exit(0 if calc.add(2, 2) == 4 else 1)\n", encoding="utf-8")
        self.assertEqual(run([MEM, "init"], root).returncode, 0)
        (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{self.py}" test_calc.py']}), encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-q", "-m", "base")
        self._git(root, "remote", "add", "origin", str(base / "remote.git"))
        self._git(root, "push", "-q", "-u", "origin", "main")
        self._git(root, "checkout", "-q", "-b", "agent/issue-12")
        (root / "calc.py").write_text("def add(a, b):\n    return a %s b\n" % ("+" if good else "//"), encoding="utf-8")
        self._git(root, "commit", "-q", "-am", "fix add")
        self.env = dict(os.environ, AGENT_GH=f'"{self.py}" "{(tools / "gh.py").as_posix()}"')
        self.tools = tools
        return root

    def _calls(self):
        f = self.tools / "gh_calls.jsonl"
        return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def test_pr_opens_a_draft_with_the_evidence_after_a_green_gate(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            r = run([MEM, "pr", "--title", "Fix add", "--issue", "12", "--base", "origin/main", "--cost-usd", "0.4", "--dry-run"], root, env=self.env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("would push `agent/issue-12`", r.stdout)
            self.assertEqual([c[:2] for c in self._calls()], [["pr", "list"]])  # a dry run opens nothing
            r = run([MEM, "pr", "--title", "Fix add", "--issue", "12", "--base", "origin/main", "--cost-usd", "0.4"], root, env=self.env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("draft pull request opened", r.stdout)
            self.assertIn("https://example.invalid/pull/7", r.stdout)
            create = [c for c in self._calls() if c[:2] == ["pr", "create"]]
            self.assertEqual(len(create), 1)
            self.assertIn("--draft", create[0])
            self.assertEqual(create[0][create[0].index("--base") + 1], "main")
            self.assertFalse(any("merge" in c for c in self._calls()))
            body = (self.tools / "pr_body.md").read_text(encoding="utf-8")
            for text in ("Gate: PASSED for exactly this code", "Review risk: MEDIUM", "Cost: $0.40", "Closes #12",
                         "no test was shown to fail before the change", "the agent does not merge"):
                self.assertIn(text, body)
            self.assertIn("agent/issue-12", self._git(Path(t) / "remote.git", "branch", "--list"))  # the branch was pushed

    def test_pr_refuses_a_red_gate_a_duplicate_and_work_that_is_not_committed(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t, good=False)
            r = run([MEM, "pr", "--title", "Fix add", "--issue", "12", "--base", "origin/main"], root, env=self.env)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("The gate is red. No pull request was opened.".lower(), r.stdout.lower())
            self.assertEqual(self._calls(), [])  # nothing reached GitHub
            self.assertNotIn("agent/issue-12", self._git(Path(t) / "remote.git", "branch", "--list"))
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            (self.tools / "open_prs.json").write_text(json.dumps([
                {"number": 3, "title": "Other work", "headRefName": "x", "body": "nothing", "url": "u3"},
                {"number": 5, "title": "Add fix", "headRefName": "someone/else", "body": "Fixes #12", "url": "u5"}]), encoding="utf-8")
            r = run([MEM, "pr", "--title", "Fix add", "--issue", "12", "--base", "origin/main"], root, env=self.env)
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
            self.assertIn("#5 Add fix", r.stdout)
            self.assertNotIn("#3", r.stdout)
            self.assertFalse([c for c in self._calls() if c[:2] == ["pr", "create"]])
            (root / "calc.py").write_text("def add(a, b):\n    return b + a\n", encoding="utf-8")
            r = run([MEM, "pr", "--title", "Fix add", "--base", "origin/main"], root, env=self.env)
            self.assertEqual(r.returncode, 2)
            self.assertIn("not committed", r.stderr)
            self._git(root, "checkout", "-q", "--", "calc.py")
            self._git(root, "checkout", "-q", "main")
            r = run([MEM, "pr", "--title", "Fix add", "--base", "origin/main"], root, env=self.env)
            self.assertEqual(r.returncode, 2)
            self.assertIn("its own branch", r.stderr)

    def test_gate_and_evidence_say_when_the_branch_is_behind_the_default_branch(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            m = lambda *a: run([MEM, *a], root, stdin="", env=self.env)
            ev = m("evidence", "--base", "origin/main").stdout
            self.assertIn("- Base branch: up to date with origin/main (as of the last fetch)", ev)
            self.assertNotIn("behind origin/main", m("gate", "--force").stdout)
            other = Path(t) / "other"                       # another person merges a commit to main
            self._git(Path(t), "clone", "-q", "-b", "main", "remote.git", "other")
            (other / "notes.md").write_text("one\n", encoding="utf-8")
            self._git(other, "add", "-A")
            self._git(other, "commit", "-q", "-m", "notes")
            self._git(other, "push", "-q", "origin", "main")
            self._git(root, "fetch", "-q", "origin")
            g = m("gate", "--force")
            self.assertEqual(g.returncode, 0, g.stdout)         # a warning: the gate does not block
            self.assertIn("gate WARNING: the branch is 1 commit(s) behind origin/main (as of the last fetch): "
                          "the checks saw code that is not the code of a merge", g.stdout)
            self.assertNotIn("a merge has conflicts", g.stdout)
            ev = m("evidence", "--base", "origin/main").stdout
            self.assertIn("the checks did not run on a merge with origin/main (1 commit(s) behind)", ev)
            self.assertNotIn("has conflicts", ev)
            (other / "calc.py").write_text("def add(a, b):\n    return sum([a, b])\n", encoding="utf-8")  # the same line as the branch
            self._git(other, "commit", "-q", "-am", "other fix")
            self._git(other, "push", "-q", "origin", "main")
            self._git(root, "fetch", "-q", "origin")
            g = m("gate", "--force")
            self.assertIn("2 commit(s) behind origin/main (as of the last fetch), and a merge has conflicts", g.stdout)
            ev = m("evidence", "--base", "origin/main").stdout
            self.assertRegex(ev, r"Review risk: HIGH \(.*a merge with origin/main has conflicts")
            self.assertEqual(self._git(root, "status", "--porcelain", "--untracked-files=no").strip(), "")  # the check changed no file

    def test_evidence_gives_a_high_review_risk_for_a_change_to_ci_or_dependencies(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self.assertIn("Review risk: HIGH (the gate did not pass)", run([MEM, "evidence", "--base", "origin/main"], root).stdout)
            self.assertEqual(run([MEM, "gate"], root, stdin="").returncode, 0)
            out = run([MEM, "evidence", "--base", "origin/main"], root).stdout
            self.assertIn("Review risk: MEDIUM", out)  # a small change, but checks have no record
            self.assertIn("Cost: not recorded", out)
            (root / "requirements.txt").write_text("requests==2.0\n", encoding="utf-8")
            (root / ".github/workflows").mkdir(parents=True)
            (root / ".github/workflows/ci.yml").write_text("name: x\n", encoding="utf-8")
            self._git(root, "add", "-A")
            self.assertEqual(run([MEM, "gate"], root, stdin="").returncode, 0)
            out = run([MEM, "evidence", "--base", "origin/main"], root).stdout
            self.assertIn("Review risk: HIGH", out)
            self.assertNotIn("the gate did not pass", out)
            self.assertIn("it changes CI, the hooks or the gate", out)
            self.assertIn("it changes dependencies", out)

    def test_issue_workflow_template_keeps_the_gate_and_the_pull_request_outside_the_agent(self):
        wf = (PACK / "templates/ci/agent-issue.yml").read_text(encoding="utf-8")
        self.assertNotIn("\t", wf)
        for text in ("types: [labeled]", "github.event.label.name == 'agent'", "--max-turns", "--max-budget-usd",
                     "$MEMORY pr --title", "gh issue comment", "Do not push. Do not open a pull request. Do not merge."):
            self.assertIn(text, wf)
        runs = "\n".join(re.findall(r"^\s+run: \|\n((?:\s{10,}.*\n?)+)", wf, re.M))
        self.assertTrue(runs)
        # text from the issue reaches a shell only through an environment variable, never by interpolation
        self.assertNotIn("github.event.issue.title }}", runs)
        self.assertNotIn("github.event.issue.body }}", runs)
        self.assertNotIn("gh pr merge", wf)
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            r = run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-issue-workflow"], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((root / ".github/workflows/agent-issue.yml").is_file())
            self.assertIn("ANTHROPIC_API_KEY", r.stdout)
            self.assertEqual(run([INST, "uninstall", root], root).returncode, 0)
            self.assertFalse((root / ".github").exists())


class TriageAndFactoryTests(unittest.TestCase):
    """Triage of a requirement before work, and the numbers of the agent line."""

    def _repo(self, t):
        root = Path(t)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
        self.assertEqual(run([MEM, "init"], root).returncode, 0)
        return root

    def test_triage_sends_a_thin_issue_back_with_questions(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            r = run([MEM, "triage"], root, stdin="Login is broken")
            self.assertEqual(r.returncode, 4)
            self.assertIn("### Before work can start on this issue", r.stdout)
            self.assertIn("What happens now, and what must happen after the change?", r.stdout)
            (root / "issue.md").write_text("# Export is wrong\n\nThe monthly export gives the wrong numbers for some customers, "
                                           "and we need this fixed before the end of the quarter.\n", encoding="utf-8")
            r = run([MEM, "triage", "--file", "issue.md", "--json"], root)
            self.assertEqual(r.returncode, 4)
            data = json.loads(r.stdout)
            self.assertEqual((data["result"], data["type"]), ("NEEDS-INFO", "fix"))
            self.assertIn("How can the problem be seen?", data["questions"][0])
            template = "## Steps to reproduce\n\n## Expected behaviour\n\n## Actual behaviour\n"
            self.assertEqual(run([MEM, "triage"], root, stdin=template).returncode, 4)

    def test_triage_lets_a_workable_issue_pass(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            issue = ("`DataArray.integrate` has a `dim` argument, but `Dataset.integrate` has a `coord` argument.\n"
                     "It should be `coord` in both. Should this need a deprecation cycle?\n")
            r = run([MEM, "triage"], root, stdin=issue)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("triage: READY", r.stdout)
            # a long text with empty template sections is still workable: a note, not a stop
            long_text = issue * 6 + "\n## Other comments\n\n## Release notes\n"
            r = run([MEM, "triage"], root, stdin=long_text)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("note: Fill in the empty sections", r.stdout)
            self.assertEqual(run([MEM, "triage"], Path(t).parent, stdin=issue).returncode, 0)  # works without .agent-memory/

    def test_triage_subagent_and_workflow_step_are_installed(self):
        wf = (PACK / "templates/ci/agent-issue.yml").read_text(encoding="utf-8")
        self.assertLess(wf.index("- name: Triage"), wf.index("- name: Agent"))
        self.assertIn("if: steps.triage.outputs.ready == 'true'", wf)
        self.assertIn("$MEMORY triage --file .agent-issue.md", wf)
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            self.assertEqual(run([INST, "project", root, "--full", "--no-upstream", "--profile", "none"], root).returncode, 0)
            agent = (root / ".claude/agents/triage.md").read_text(encoding="utf-8")
            self.assertIn("tools: Read, Grep, Glob", agent)  # it cannot write code
            self.assertIn("TRIAGE: ASK", agent)
            self.assertTrue((root / ".agents/skills/triage/SKILL.md").is_file())

    def test_factory_report_counts_merges_time_cost_and_reverts(self):
        import datetime
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            tools = root / "tools"
            tools.mkdir()
            (tools / "gh.py").write_text(FAKE_GH, encoding="utf-8")
            now = datetime.datetime.now(datetime.timezone.utc)
            iso = lambda hours: (now - datetime.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
            body = "## Verification evidence\n- Review risk: LOW (small change)\n- Cost: $0.50 (given by the caller)\n"
            prs = [
                {"number": 1, "title": "Fix add", "headRefName": "agent/issue-1", "state": "MERGED", "isDraft": False,
                 "createdAt": iso(50), "mergedAt": iso(48), "closedAt": iso(48), "body": body},
                {"number": 2, "title": "Fix sub", "headRefName": "agent/issue-2", "state": "CLOSED", "isDraft": False,
                 "createdAt": iso(40), "mergedAt": None, "closedAt": iso(30), "body": "- Review risk: HIGH (it changes dependencies)\n"},
                {"number": 3, "title": "Fix mul", "headRefName": "agent/issue-3", "state": "OPEN", "isDraft": True,
                 "createdAt": iso(5), "mergedAt": None, "closedAt": None, "body": ""},
                {"number": 4, "title": "Human work", "headRefName": "feature/x", "state": "MERGED", "isDraft": False,
                 "createdAt": iso(20), "mergedAt": iso(19), "closedAt": iso(19), "body": ""},
                {"number": 5, "title": "Revert \"Fix add\"", "headRefName": "revert-1", "state": "MERGED", "isDraft": False,
                 "createdAt": iso(10), "mergedAt": iso(9), "closedAt": iso(9), "body": "Reverts owner/repo#1"},
                {"number": 6, "title": "Old agent work", "headRefName": "agent/issue-0", "state": "MERGED", "isDraft": False,
                 "createdAt": iso(24 * 90), "mergedAt": iso(24 * 89), "closedAt": iso(24 * 89), "body": ""},
            ]
            (tools / "open_prs.json").write_text(json.dumps(prs), encoding="utf-8")
            py = sys.executable.replace("\\", "/")
            env = dict(os.environ, AGENT_GH=f'"{py}" "{(tools / "gh.py").as_posix()}"')
            run([MEM, "triage"], root, stdin="Login is broken")
            run([MEM, "triage"], root, stdin="`add(2, 2)` returns 0. It should return 4.")
            r = run([MEM, "factory"], root, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for text in ("pull requests: 3 opened · 1 merged · 1 closed without merge · 1 open (1 drafts)",
                         "merge rate (of the decided ones): 50% (95% interval",
                         "time to merge: median 2.0 hours",
                         "cost: $0.50 in 1 of 3 pull requests",
                         "review risk: HIGH 1 · LOW 1",
                         "stability: 1 of 1 merged pull requests were reverted",
                         "triage: 1 ready · 1 sent back with questions"):
                self.assertIn(text, r.stdout)
            data = json.loads(run([MEM, "factory", "--json"], root, env=env).stdout)
            self.assertEqual(data["github"]["revert_rate"], 1.0)
            self.assertIsNone(data["github"]["cost_per_merged_usd"])  # one pull request has no cost: no average is given
            env_bad = dict(os.environ, AGENT_GH=f'"{py}" -c "import sys; sys.exit(1)"')
            r = run([MEM, "factory"], root, env=env_bad)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("GitHub: not available", r.stdout)


if __name__ == "__main__":
    unittest.main()
