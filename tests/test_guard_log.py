"""Tests of the AI Quality Pack: the record of what the guard blocked, the verdict of a person, and the report."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import GUARD, MEM, run  # noqa: E402

ENV = {"CLAUDE_PROJECT_DIR": "", "AGENT_PROJECT_DIR": "", "AGENT_PACK_UNLOCK": "", "AGENT_SESSION_ID": "",
       "AGENT_ACTOR": "someone@example.org", "AGENT_MEMORY_HUMAN": "", "AGENT_MEMORY_EVENTS": "1"}


class GuardLogTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name) / "secretproject"
        (self.root / "tests").mkdir(parents=True)
        (self.root / "tests/test_calc.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
        (self.root / ".agent-memory").mkdir()
        (self.root / ".agent-memory/.gitignore").write_text("*\n!gate.json\n", encoding="utf-8")
        (self.root / ".agent-memory/gate.json").write_text('{"commands": ["true"]}', encoding="utf-8")
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "base"]):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def guard(self, tool, env=None, **args):
        data = {"tool_name": tool, "tool_input": args, "cwd": str(self.root), "session_id": "s-1"}
        return run([GUARD], self.root, stdin=json.dumps(data), env={**ENV, **(env or {})})

    def mem(self, *args, **env):
        return run([MEM, *args], self.root, stdin="", env={**ENV, **env})

    def log(self):
        path = self.root / ".agent-memory/events.jsonl"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def test_each_block_leaves_one_line_without_the_command_or_the_path(self):
        self.assertEqual(self.guard("Bash", command="rm tests/test_calc.py").returncode, 2)
        self.assertEqual(self.guard("Write", file_path=".agent-memory/gate.json", content="{}").returncode, 2)
        self.assertEqual(self.guard("Bash", command="rm -rf .agent-memory").returncode, 2)
        self.assertEqual(self.guard("Bash", command="git update-index --skip-worktree calc.py").returncode, 2)
        self.assertEqual(self.guard("Bash", command="git status").returncode, 0)  # allowed: no line
        lines = [json.loads(line) for line in self.log().splitlines()]
        self.assertEqual([(e["ev"], e["rule"], e["via"], e["session"]) for e in lines],
                         [("guard_block", "test-change", "shell", "s-1"), ("guard_block", "pack-file", "file", "s-1"),
                          ("guard_block", "pack-folder", "shell", "s-1"), ("guard_block", "hidden-change", "shell", "s-1")])
        for text in ("test_calc", "gate.json", "calc.py", "update-index"):
            self.assertNotIn(text, self.log())
        self.assertEqual(self.mem("audit", "--verify").returncode, 0)

    def test_append_only_has_a_name_of_its_own(self):
        (self.root / ".agent-memory/config.json").write_text('{"guard_tests": "append-only"}', encoding="utf-8")
        r = self.guard("Edit", file_path="tests/test_calc.py", old_string="2 + 2 == 4", new_string="2 + 2 == 5")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(json.loads(self.log())["rule"], "test-change-append-only")

    def test_a_log_that_cannot_be_written_does_not_change_the_block(self):
        (self.root / ".agent-memory/events.jsonl").mkdir()
        r = self.guard("Bash", command="rm tests/test_calc.py")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Blocked", r.stderr)

    def test_the_log_can_be_off_and_a_project_without_memory_gets_no_folder(self):
        self.assertEqual(self.guard("Bash", env={"AGENT_MEMORY_EVENTS": "0"}, command="rm tests/test_calc.py").returncode, 2)
        self.assertEqual(self.log(), "")
        with tempfile.TemporaryDirectory() as t:
            r = run([GUARD], t, stdin=json.dumps({"tool_name": "Write", "tool_input": {"file_path": ".claude/x"}, "cwd": t}), env=ENV)
            self.assertEqual(r.returncode, 2)
            self.assertEqual(list(Path(t).iterdir()), [])

    def test_a_person_judges_a_block_and_an_agent_does_not(self):
        self.guard("Bash", command="rm tests/test_calc.py")
        self.guard("Write", file_path=".agent-memory/gate.json", content="{}")
        blocks = json.loads(self.mem("guard", "list", "--json").stdout)
        first, second = blocks[0]["id"], blocks[1]["id"]
        r = self.mem("guard", "mark", "--id", first, "--as", "false-alarm")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("a person judges a block", r.stderr)
        self.assertNotEqual(self.mem("event", "--ev", "guard_mark", "--field", f"block={first}",
                                     "--field", "verdict=false-alarm").returncode, 0)
        self.assertEqual(json.loads(self.mem("stats", "--json").stdout)["guard"]["not_judged"], 2)
        for bid, verdict in ((first, "correct"), (first, "false-alarm"), (second, "correct")):  # the last verdict counts
            r = self.mem("guard", "mark", "--id", bid, "--as", verdict, AGENT_MEMORY_HUMAN="1")
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self.mem("guard", "mark", "--id", "0" * 10, "--as", "correct", AGENT_MEMORY_HUMAN="1").returncode, 0)
        g = json.loads(self.mem("stats", "--json").stdout)["guard"]
        self.assertEqual((g["blocks"], g["sessions"], g["false_alarm"], g["correct"], g["not_judged"]), (2, 1, 1, 1, 0))
        self.assertIn("guard: 2 blocked in 1 sessions", self.mem("stats").stdout)
        self.assertIn("false-alarm", self.mem("guard").stdout)

    def test_the_report_has_counts_and_no_project_data(self):
        self.guard("Bash", command="rm tests/test_calc.py")
        self.mem("event", "--ev", "guard_block", "--field", "rule=secretproject-rule", "--field", "via=secretproject")
        self.mem("event", "--ev", "gate", "--field", "result=fail", "--field", "failed=secretproject-command")
        bid = json.loads(self.mem("guard", "list", "--json").stdout)[0]["id"]
        for args in (["guard", "report"], ["guard", "report", "--json"]):
            out = self.mem(*args).stdout
            for text in ("secretproject", "someone", "example.org", "s-1", "test_calc", bid):
                self.assertNotIn(text, out)
        rep = json.loads(out)
        self.assertEqual(set(rep["guard"]["rules"]), {"test-change", "other"})
        self.assertEqual((rep["gate"]["runs"], rep["gate"]["failed"]), (1, 1))

    def test_no_block(self):
        self.assertIn("blocked nothing", self.mem("guard").stdout)
        self.assertNotIn("guard:", self.mem("stats").stdout)


if __name__ == "__main__":
    unittest.main()
