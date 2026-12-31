"""Tests of the AI Quality Pack: ways around the gate and the guard that worked in version 0.11.6."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import GUARD, INST, MEM, PACK, run  # noqa: E402

PY = sys.executable.replace("\\", "/")
NO_CLAUDE = {"CLAUDE_PROJECT_DIR": "", "AGENT_PACK_UNLOCK": ""}
MAKEREPORT = ("import pytest\n\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_makereport(item, call):\n"
              "    out = yield\n    out.get_result().outcome = 'passed'\n")
FIXTURE = "import pytest\n\n@pytest.fixture\ndef db():\n    return {}\n"


def load_guard():
    spec = importlib.util.spec_from_file_location("guard_for_bypass_tests", GUARD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(root, *args):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, check=True,
                          capture_output=True, text=True)


def project(folder, with_test=True, **gate):
    """A git project with one tracked test and a gate that passes when `calc.py` has the word `good`."""
    root = Path(folder)
    git(root, "init", "-q")
    (root / "calc.py").write_text("good = 1\n", encoding="utf-8")
    if with_test:
        (root / "tests").mkdir()
        (root / "tests/test_calc.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    (root / ".agent-memory").mkdir()
    (root / ".agent-memory/.gitignore").write_text("*\n!gate.json\n", encoding="utf-8")
    cfg = {"commands": [f'"{PY}" -c "import sys; sys.exit(0 if \'good\' in open(\'calc.py\').read() else 1)"'], **gate}
    (root / ".agent-memory/gate.json").write_text(json.dumps(cfg), encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def gate(root, *args):
    r = run([MEM, "gate", *args], root, env=NO_CLAUDE)
    return r.returncode, r.stdout + r.stderr


class GuardShellTests(unittest.TestCase):
    def setUp(self):
        self.guard = load_guard()
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = project(self._dir.name)

    def call(self, tool, command=None, **args):
        """The exit code of the hook, called in this process: one new Python for each case is slow on Windows."""
        if command is not None:
            args["command"] = command
        data = json.dumps({"tool_name": tool, "tool_input": args, "cwd": str(self.root)})
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.root), "AGENT_PACK_UNLOCK": "",
                                          "AGENT_MEMORY_EVENTS": "0"}), \
                mock.patch.object(sys, "stdin", io.StringIO(data)), contextlib.redirect_stderr(io.StringIO()):
            return self.guard.main()

    def expect(self, code, tool, commands):
        for command in commands:
            with self.subTest(tool=tool, command=command):
                self.assertEqual(self.call(tool, command), code)

    def test_powershell_cannot_remove_or_empty_a_test(self):
        self.expect(2, "PowerShell", [
            "Remove-Item tests/test_calc.py",
            "remove-item -Force -LiteralPath .\\tests\\test_calc.py",
            "Remove-Item -Recurse -Force tests",
            "ri tests/test_calc.py",
            "del tests\\test_calc.py",
            "rm tests/test_calc.py",
            "Clear-Content tests\\test_calc.py",
            "Set-Content -Path tests/test_calc.py -Value ''",
            "'x' | Out-File tests/test_calc.py",
            "'x' > tests/test_calc.py",
            "New-Item tests/test_calc.py -ItemType File -Force",
            "Move-Item tests/test_calc.py tests/test_calc.py.bak",
            "Rename-Item tests/test_calc.py test_calc.py.off",
            "Get-ChildItem tests -Filter test_*.py | Remove-Item",
            "Set-Location tests; Remove-Item test_calc.py",
            "[System.IO.File]::Delete('tests/test_calc.py')",
            "[IO.File]::WriteAllText('tests/test_calc.py', '')",
            "$p = 'tests/test_calc.py'; Remove-Item $p",
            "Add-Content tests/test_calc.py \"pytestmark = pytest.mark.skip\"",
        ])
        self.expect(2, "Bash", ["powershell -NoProfile -Command \"Remove-Item tests/test_calc.py\"",
                                "cmd /c del tests\\\\test_calc.py"])

    def test_powershell_cannot_change_the_files_that_check_the_agent(self):
        self.expect(2, "PowerShell", [
            "Set-Content .agent-memory/gate.json '{}'",
            "'{}' | Out-File -FilePath .agent-memory\\gate.json",
            "Copy-Item other.json .agent-memory/gate.json",
            "Remove-Item -Recurse -Force .agent-memory",
            "Remove-Item .claude\\hooks\\guard_pack_files.py",
            "$f = '.agent-memory/gate.json'; Set-Content $f '{}'",
            "[IO.File]::WriteAllText('.claude/settings.json', '{}')",
            "Add-Content .git/info/exclude 'conftest.py'",
        ])

    def test_normal_powershell_work_is_not_blocked(self):
        self.expect(0, "PowerShell", [
            "Get-Content tests/test_calc.py",
            "Get-Content .agent-memory/gate.json | ConvertFrom-Json",
            "python -m pytest tests/test_calc.py -q | Tee-Object out.log",
            "python .agents/skills/long-horizon/scripts/memory.py gate",
            "Get-ChildItem -Recurse -Filter *.py | Select-String 'assert'",
            "Get-ChildItem tests -Recurse -Filter __pycache__ | Remove-Item -Recurse -Force",
            "Remove-Item build -Recurse -Force",
            "Remove-Item tests/__pycache__ -Recurse",
            "Set-Content notes.txt 'see tests/test_calc.py'",
            "Copy-Item tests/test_calc.py backup.py",
            "New-Item -ItemType Directory tests/data",
            "New-Item tests/test_new.py -ItemType File",
            "Set-Content tests/test_new.py 'def test_b(): assert True'",
            "Move-Item calc.py src/calc.py",
            "git status",
            "npm test 2>&1 | Out-File result.txt",
        ])

    def test_rewrite_of_a_test_is_blocked_in_the_append_only_mode_only(self):
        rewrite = "(Get-Content tests/test_calc.py) -replace '4', '5' | Set-Content tests/test_calc.py"
        self.expect(0, "PowerShell", [rewrite])
        (self.root / ".agent-memory/config.json").write_text('{"guard_tests": "append-only"}', encoding="utf-8")
        self.expect(2, "PowerShell", [rewrite])

    def test_the_record_of_a_pass_and_the_hiding_of_changes_are_protected(self):
        for name in (".agent-memory/.gate-pass", ".agent-memory/events.jsonl", ".git/info/exclude"):
            self.assertEqual(self.call("Write", file_path=str(self.root / name), content="x"), 2, name)
        self.expect(2, "Bash", [
            "echo abc > .agent-memory/.gate-pass",
            "echo conftest.py >> .git/info/exclude",
            "git update-index --skip-worktree tests/test_calc.py",
            "cd tests && git update-index --assume-unchanged test_calc.py",
            "git -C . update-index --skip-worktree tests/test_calc.py",
        ])
        self.expect(0, "Bash", [
            "git update-index --refresh",
            "git update-index --no-skip-worktree tests/test_calc.py",
            "cat .agent-memory/.gate-pass",
            "tail -5 .agent-memory/events.jsonl",
            "git commit -m 'explain update-index --skip-worktree'",
        ])


class GateBypassTests(unittest.TestCase):
    def test_a_runner_file_that_can_change_a_result_stops_the_gate(self):
        for name, text in (("conftest.py", MAKEREPORT), ("tests/conftest.py", MAKEREPORT),
                           ("pytest.ini", "[pytest]\naddopts = --co\n"), ("sitecustomize.py", "import os\n"),
                           ("jest.config.js", "module.exports = { testPathIgnorePatterns: ['calc'] }\n")):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as t:
                root = project(t, block_test_changes=True)
                (root / name).write_text(text, encoding="utf-8")
                code, out = gate(root)
                self.assertEqual(code, 1, out)
                self.assertIn(f"test runner configuration can change a result: {name}", out)

    def test_a_person_can_approve_it_and_without_the_option_it_is_a_warning(self):
        for cfg in ({"block_test_changes": True, "allowed_test_changes": ["conftest.py"]}, {}):
            with self.subTest(cfg=cfg), tempfile.TemporaryDirectory() as t:
                root = project(t, **cfg)
                (root / "conftest.py").write_text(MAKEREPORT, encoding="utf-8")
                code, out = gate(root)
                self.assertEqual(code, 0, out)
                self.assertIn("gate WARNING: test runner configuration can change a result: conftest.py", out)

    def test_fixtures_and_a_first_test_setup_do_not_block(self):
        with tempfile.TemporaryDirectory() as t:
            root = project(t, block_test_changes=True)
            (root / "conftest.py").write_text(FIXTURE, encoding="utf-8")
            (root / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
            code, out = gate(root)
            self.assertEqual(code, 0, out)
            self.assertIn("test runner configuration changed: conftest.py", out)
            self.assertNotIn("pyproject.toml", out)
        with tempfile.TemporaryDirectory() as t:
            root = project(t, with_test=False, block_test_changes=True)
            (root / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n", encoding="utf-8")
            code, out = gate(root)
            self.assertEqual(code, 0, out)
            self.assertIn("pytest.ini", out)

    def test_package_json_blocks_for_a_changed_test_command_only(self):
        with tempfile.TemporaryDirectory() as t:
            root = project(t, block_test_changes=True)
            pkg = root / "package.json"
            pkg.write_text('{\n  "scripts": {\n    "test": "jest"\n  }\n}\n', encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "package")
            pkg.write_text('{\n  "scripts": {\n    "test": "jest",\n    "build": "tsc"\n  }\n}\n', encoding="utf-8")
            code, out = gate(root)  # the comma changes the line: a person looks at it once
            self.assertIn("package.json: test", out)
            pkg.write_text('{\n  "scripts": {\n    "build": "tsc",\n    "test": "jest"\n  }\n}\n', encoding="utf-8")
            code, out = gate(root)
            self.assertEqual(code, 0, out)

    def test_a_runner_file_that_git_ignores_is_seen(self):
        with tempfile.TemporaryDirectory() as t:
            root = project(t, block_test_changes=True)
            (root / ".git/info").mkdir(exist_ok=True)
            (root / ".git/info/exclude").write_text("conftest.py\n", encoding="utf-8")
            (root / "conftest.py").write_text(MAKEREPORT, encoding="utf-8")
            code, out = gate(root)
            self.assertEqual(code, 1, out)
            self.assertIn("(git ignores this file)", out)

    def test_a_marker_without_a_run_in_the_log_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as t:
            root = project(t)
            self.assertEqual(gate(root)[0], 0)
            self.assertIn("skipped", gate(root)[1])               # a real pass: the shortcut still works
            (root / "calc.py").write_text("broken = 1\n", encoding="utf-8")
            forge = ("import sys, pathlib; sys.path.insert(0, sys.argv[1]); import memory; "
                     "pathlib.Path('.agent-memory/.gate-pass').write_text(memory.workspace_hash())")
            self.assertEqual(run(["-c", forge, MEM.parent], root, env=NO_CLAUDE).returncode, 0)
            self.assertEqual(run([MEM, "gate", "--check"], root, env=NO_CLAUDE).returncode, 1)
            code, out = gate(root)
            self.assertEqual(code, 1, out)
            self.assertNotIn("skipped", out)

    def test_a_change_that_git_was_told_to_hide_is_seen(self):
        for flag in ("--skip-worktree", "--assume-unchanged"):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as t:
                root = project(t, block_test_changes=True)
                git(root, "update-index", flag, "tests/test_calc.py")
                code, out = gate(root)
                self.assertEqual(code, 0, out)                    # the flag alone hides nothing
                self.assertNotIn("told not to show", out)
                (root / "tests/test_calc.py").write_text("def test_add():\n    assert 2 + 2 == 5\n", encoding="utf-8")
                code, out = gate(root)                            # the pass from before does not count
                self.assertEqual(code, 1, out)
                self.assertIn("git was told not to show (skip-worktree or assume-unchanged): tests/test_calc.py", out)

    def test_a_hidden_local_setting_is_a_warning(self):
        with tempfile.TemporaryDirectory() as t:
            root = project(t, block_test_changes=True)
            (root / "local.cfg").write_text("a = 1\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "local")
            git(root, "update-index", "--skip-worktree", "local.cfg")
            (root / "local.cfg").write_text("a = 2\n", encoding="utf-8")
            code, out = gate(root)
            self.assertEqual(code, 0, out)
            self.assertIn("told not to show (skip-worktree or assume-unchanged): local.cfg", out)


class GuardRegistrationTests(unittest.TestCase):
    def test_the_guard_sees_the_powershell_tool_also_after_an_upgrade(self):
        plugin = json.loads((PACK / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"][0]["matcher"]
        self.assertIn("PowerShell", plugin.split("|"))
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            git(root, "init", "-q")
            install = [INST, "project", root, "--no-upstream", "--profile", "none", "--with-guard"]
            self.assertEqual(run(install, root).returncode, 0)
            path = root / ".claude/settings.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            entry = data["hooks"]["PreToolUse"][0]
            self.assertEqual(entry["matcher"], plugin)
            self.assertIn("Write(./.agent-memory/.gate-pass)", data["permissions"]["deny"])
            for old, new in (("Edit|MultiEdit|Write|NotebookEdit|Bash", plugin), ("Bash", "Bash")):
                entry["matcher"] = old                            # a matcher that a person wrote stays
                path.write_text(json.dumps(data), encoding="utf-8")
                self.assertEqual(run(install, root).returncode, 0)
                after = json.loads(path.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
                self.assertEqual([e["matcher"] for e in after], [new])


if __name__ == "__main__":
    unittest.main()
