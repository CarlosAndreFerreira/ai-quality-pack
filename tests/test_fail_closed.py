"""Tests of the AI Quality Pack: a hook that fails, is too slow or gets bad input does not let the agent go on in silence."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import GUARD, INST, MEM, PACK, run  # noqa: E402

ENV = {"CLAUDE_PROJECT_DIR": "", "AGENT_PROJECT_DIR": "", "AGENT_PACK_UNLOCK": "", "AGENT_MEMORY_EVENTS": "0"}
AGY = PACK / "templates/antigravity/hooks/aqp_agy_hook.py"


def git(root, *args):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, check=True, capture_output=True)


class Base(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name) / "repo"
        (self.root / ".agent-memory").mkdir(parents=True)
        git(self.root, "init", "-q")

    def guard(self, tool, root=None, **args):
        data = {"tool_name": tool, "tool_input": args, "cwd": str(root or self.root)}
        return run([GUARD], root or self.root, stdin=json.dumps(data), env=ENV).returncode


class GuardFailureTests(Base):
    def test_input_that_the_guard_cannot_read_blocks(self):
        for text in ("", "{not json", "[1]", '"text"'):
            r = run([GUARD], self.root, stdin=text, env=ENV)
            self.assertEqual(r.returncode, 2, text)
            self.assertIn("did not check this call", r.stderr)
        self.assertEqual(run([GUARD], self.root, stdin="{not json", env={**ENV, "AGENT_PACK_UNLOCK": "1"}).returncode, 0)

    def test_an_error_in_the_guard_blocks_and_leaves_a_record(self):
        (self.root / ".agents/skills/long-horizon/scripts").mkdir(parents=True)
        shutil.copy2(MEM, self.root / ".agents/skills/long-horizon/scripts/memory.py")
        broken = self.root / "guard.py"
        text = GUARD.read_text(encoding="utf-8")
        self.assertEqual(text.count("def check(data: dict):\n"), 1)
        broken.write_text(text.replace("def check(data: dict):\n", "def check(data: dict):\n    raise RuntimeError('x')\n"), encoding="utf-8")
        data = {"tool_name": "Write", "tool_input": {"file_path": "app.py"}, "cwd": str(self.root)}
        r = run([broken], self.root, stdin=json.dumps(data), env={**ENV, "AGENT_MEMORY_EVENTS": "1"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("RuntimeError", r.stderr)
        self.assertIn('"guard-error"', (self.root / ".agent-memory/events.jsonl").read_text(encoding="utf-8"))

    def test_a_test_file_with_an_accent_in_its_name(self):
        (self.root / "tests").mkdir()
        name = "tests/test_ação.py"
        (self.root / name).write_text("def test_a():\n    assert True\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "base")
        data = {"tool_name": "Write", "tool_input": {"file_path": name, "content": ""}, "cwd": str(self.root)}
        r = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(data, ensure_ascii=False).encode("utf-8"), cwd=self.root,
                           capture_output=True, env={**os.environ, **ENV})
        self.assertEqual(r.returncode, 2, r.stderr)
        (self.root / ".agent-memory/gate.json").write_text(
            json.dumps({"commands": [f'"{sys.executable}" -c "pass"'], "block_test_changes": True}), encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "gate")
        (self.root / name).unlink()
        r = run([MEM, "gate"], self.root, env=ENV)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("test file deleted", r.stdout + r.stderr)


class GitHookTests(Base):
    def test_the_agent_cannot_add_a_git_hook(self):
        self.assertEqual(self.guard("Write", file_path=".git/hooks/pre-commit", content="x"), 2)
        self.assertEqual(self.guard("Edit", file_path=".git/config", old_string="a", new_string="b"), 2)
        for command in ("echo x > .git/hooks/pre-commit", "cp x .git/hooks/pre-commit", "git config core.hooksPath /tmp/h",
                        "git config --global core.hooksPath h", "git config set core.hookspath h", "git config --unset core.hooksPath",
                        "git -c core.hooksPath=/tmp/h commit -m x", "bash -c 'git config core.hooksPath h'", "cd a && git config core.hooksPath h"):
            self.assertEqual(self.guard("Bash", command=command), 2, command)

    def test_normal_git_work_is_allowed(self):
        for command in ("git config --get core.hooksPath", "git config core.hooksPath", "git config get core.hooksPath",
                        "git config core.hooksPath 2>/dev/null || true", "bash -c 'git config --get core.hooksPath'", "ls .git/hooks/",
                        "cat .git/config", "git config user.name x", "git commit -m 'explain core.hooksPath=x'",
                        "grep -rn core.hooksPath docs", "rm -f .git/config.lock"):
            self.assertEqual(self.guard("Bash", command=command), 0, command)
        self.assertEqual(self.guard("Write", file_path="hooks/pre-commit", content="x"), 0)

    def test_the_hooks_folder_of_a_worktree(self):
        (self.root / "a.txt").write_text("a\n", encoding="utf-8")
        git(self.root, "add", "a.txt")
        git(self.root, "commit", "-qm", "base")
        tree = Path(self._dir.name) / "tree"
        git(self.root, "worktree", "add", "-q", str(tree))
        text = (tree / ".git").read_text(encoding="utf-8").partition("gitdir:")[2].strip().replace("\\", "/")
        common = text.partition("/worktrees/")[0]
        self.assertEqual(self.guard("Write", root=tree, file_path=common + "/hooks/pre-commit", content="x"), 2)
        self.assertEqual(self.guard("Write", root=tree, file_path=str(self.root / "a.txt"), content="x"), 0)


class HookLimitTests(Base):
    def test_an_install_and_an_upgrade_set_the_limits(self):
        install = [INST, "project", self.root, "--no-upstream", "--profile", "none", "--with-guard", "--with-stop-gate", "--with-codex"]
        self.assertEqual(run(install, self.root).returncode, 0)
        path, codex = self.root / ".claude/settings.json", self.root / ".codex/hooks.json"
        (self.root / ".agent-memory/gate.json").write_text('{"commands": ["true", "true"]}', encoding="utf-8")

        def hooks():
            data, cdx = json.loads(path.read_text(encoding="utf-8"))["hooks"], json.loads(codex.read_text(encoding="utf-8"))["hooks"]
            return data["Stop"][0]["hooks"][0], data["PreToolUse"][0]["hooks"][0], cdx["Stop"][0]["hooks"][0]

        def doctor():
            return run([MEM, "doctor"], self.root, env=ENV).stdout

        stop, guard, cdx = hooks()
        self.assertGreater(stop["timeout"], 21000)
        self.assertEqual((guard["onFailure"], cdx["timeout"]), ("block", stop["timeout"]))
        self.assertNotIn("the Stop hook has a limit", doctor())
        for file, event, key in ((path, "Stop", "timeout"), (path, "PreToolUse", "onFailure"), (codex, "Stop", "timeout")):
            data = json.loads(file.read_text(encoding="utf-8"))
            del data["hooks"][event][0]["hooks"][0][key]                # an install before 0.11.8
            file.write_text(json.dumps(data), encoding="utf-8")
        text = doctor()
        self.assertIn("the Stop hook has a limit of 600 s and the gate can take 1860 s", text)
        self.assertIn("onFailure", text)
        self.assertEqual(run(install, self.root).returncode, 0)
        self.assertEqual(hooks(), (stop, guard, cdx))
        data = json.loads(path.read_text(encoding="utf-8"))
        data["hooks"]["Stop"][0]["hooks"][0]["timeout"] = 30            # a value that a person wrote stays
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(run(install, self.root).returncode, 0)
        self.assertEqual(hooks()[0]["timeout"], 30)

    def test_the_plugin_files_have_the_limits(self):
        hooks = json.loads((PACK / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertGreater(hooks["Stop"][0]["hooks"][0]["timeout"], 21000)
        self.assertEqual(hooks["PreToolUse"][0]["hooks"][0]["onFailure"], "block")
        agy = json.loads((PACK / "templates/antigravity/hooks.json").read_text(encoding="utf-8"))
        self.assertGreater(agy["aqp-stop"]["Stop"][0]["timeout"], 21300)

    @unittest.skipIf(os.name == "nt", "a POSIX shell script")
    def test_the_plugin_without_python_blocks_only_in_a_project_with_the_pack(self):
        empty = Path(self._dir.name) / "bin"
        empty.mkdir()
        for tool in ("dirname", "sh"):
            (empty / tool).symlink_to(shutil.which(tool))
        for folder, code in ((self.root, 1), (Path(self._dir.name), 0)):
            r = subprocess.run([str(empty / "sh"), str(PACK / "bin/aqp-hook"), "guard"], input=b"{}", capture_output=True,
                               env={"PATH": str(empty), "CLAUDE_PROJECT_DIR": str(folder)})
            self.assertEqual(r.returncode, code, r.stderr)


class AntigravityTests(Base):
    def decide(self, guard_text, stdin=None, cwd=None):
        hooks = self.root / ".claude/hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        (hooks / "guard_pack_files.py").write_text(guard_text, encoding="utf-8")
        data = json.dumps({"cwd": str(self.root), "toolCall": {"name": "write_file", "args": {"Path": "a.py", "Content": "x"}}})
        r = run([AGY, "guard"], cwd or self.root, stdin=data if stdin is None else stdin, env=ENV)
        return json.loads(r.stdout)

    def test_a_guard_that_fails_or_is_too_slow_denies(self):
        self.assertEqual(self.decide("raise SystemExit(0)"), {"decision": "allow"})
        for text in ("raise SystemExit(1)", "import time\ntime.sleep(60)"):
            out = self.decide(text)
            self.assertEqual(out["decision"], "deny", text)
            self.assertIn("did not run", out["reason"])
        self.assertEqual(self.decide("raise SystemExit(0)", stdin="{bad")["decision"], "deny")
        with tempfile.TemporaryDirectory() as other:                    # a project that does not use the pack
            self.assertEqual(self.decide("raise SystemExit(0)", stdin="{bad", cwd=other), {"decision": "allow"})


if __name__ == "__main__":
    unittest.main()
