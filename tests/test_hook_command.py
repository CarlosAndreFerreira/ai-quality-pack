"""Tests of the AI Quality Pack: one hook command for each system, and backups that git ignores."""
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

from support import INST, MEM, git_init, run  # noqa: E402

OPTIONS = ("--no-upstream", "--profile", "none", "--with-guard", "--with-stop-gate", "--with-codex")
SELECT = 'p=python3; [ "$OS" = Windows_NT ] && p=python; "$p" '


class HookCommandTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name) / "repo"
        self.root.mkdir()
        git_init(self.root)
        self.files = [self.root / ".claude/settings.json", self.root / ".codex/hooks.json"]
        self.install()

    def install(self, *more):
        r = run([INST, "project", self.root, *OPTIONS, *more], self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def read(self):
        return [json.loads(f.read_text(encoding="utf-8")) for f in self.files]

    def write(self, data):
        for f, d in zip(self.files, data):
            f.write_text(json.dumps(d), encoding="utf-8")

    def commands(self):
        return [h["command"] for d in self.read() for entries in d["hooks"].values() for e in entries for h in e["hooks"]]

    def rename(self, name):
        """The settings as an install up to 0.11.9 wrote them on one system."""
        data = json.loads(json.dumps(self.read()).replace(json.dumps(SELECT)[1:-1], name + " "))
        self.assertNotIn("Windows_NT", json.dumps(data))
        return data

    def test_the_commands_are_the_same_on_each_system(self):
        self.assertEqual(len(self.commands()), 8)
        for command in self.commands():
            self.assertTrue(command.startswith(SELECT + '"$'), command)

    def test_an_old_install_gets_the_new_command_and_no_second_hook(self):
        new = self.read()
        for name in ("python", "python3"):
            self.write(self.rename(name))
            self.install()
            self.assertEqual(self.read(), new)
        two = self.rename("python")                                  # installed on Windows, and then on Linux
        for d, other in zip(two, self.rename("python3")):
            for event, entries in other["hooks"].items():
                d["hooks"][event] += entries
        self.write(two)
        self.install()
        self.assertEqual(self.read(), new)

    def test_a_hook_that_a_person_wrote_stays(self):
        data = self.rename("python")
        pre = data[0]["hooks"]["PreToolUse"]
        mine = {"type": "command", "command": "echo mine"}
        pre[0]["hooks"].insert(0, mine)
        pre.append(dict(json.loads(json.dumps(pre[0])), matcher="mcp__files__write"))
        self.write(data)
        self.install()
        pre = self.read()[0]["hooks"]["PreToolUse"]
        self.assertEqual(len(pre), 2)
        for e in pre:
            self.assertEqual(e["hooks"][0], mine)
            self.assertIn("Windows_NT", e["hooks"][1]["command"])

    def test_uninstall_removes_the_old_and_the_new_commands(self):
        for data in (self.read(), self.rename("python"), self.rename("python3")):
            self.write(data)
            run([INST, "uninstall", self.root], self.root)
            for f in self.files:
                self.assertNotIn("guard_pack_files", f.read_text(encoding="utf-8") if f.exists() else "")
            self.install()

    def test_doctor_reports_a_command_for_one_system(self):
        doctor = lambda env=None: run([MEM, "doctor"], self.root, env=env).stdout
        self.assertNotIn("the hooks start with", doctor())
        self.write(self.rename("python"))
        empty = Path(self._dir.name) / "empty"
        empty.mkdir()
        self.assertIn("PROBLEM: the hooks start with `python`, and this system does not have it", doctor({"PATH": str(empty)}))
        name = "python.exe" if os.name == "nt" else "python"
        (empty / name).write_text("", encoding="utf-8")
        (empty / name).chmod(0o755)
        self.assertIn("note: the hooks start with `python`", doctor({"PATH": str(empty)}))

    @unittest.skipIf(os.name == "nt", "a POSIX shell with one Python name on PATH")
    def test_the_guard_blocks_with_the_python_name_of_each_system(self):
        call = json.dumps({"tool_name": "Write", "tool_input": {"file_path": ".claude/settings.json", "content": "{}"}})
        command = self.read()[0]["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        for system, name in (("", "python3"), ("Windows_NT", "python")):
            folder = Path(self._dir.name) / name
            folder.mkdir()
            (folder / name).write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
            (folder / name).chmod(0o755)
            for tool in ("sh", "git"):
                (folder / tool).symlink_to(shutil.which(tool))
            env = {"PATH": str(folder), "OS": system, "CLAUDE_PROJECT_DIR": str(self.root), "HOME": str(self.root)}
            r = subprocess.run([str(folder / "sh"), "-c", command], cwd=self.root, input=call, capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("Blocked", r.stderr)


class BackupTests(unittest.TestCase):
    def test_git_ignores_the_backups_of_an_upgrade(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            git_init(root)
            args = [INST, "project", root, "--no-upstream", "--profile", "none", "--with-guard"]
            run(args, root)
            (root / ".claude/hooks/guard_pack_files.py").write_text("old", encoding="utf-8")
            r = run([*args, "--upgrade"], root)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(list(root.glob(".claude/hooks/.backup/*/guard_pack_files.py")))
            self.assertTrue(list(root.glob(".agents/skills/.backup/*/evaluator/SKILL.md")))
            files = subprocess.run(["git", "status", "--short", "-uall"], cwd=root, capture_output=True, text=True).stdout
            self.assertIn("guard_pack_files.py", files)
            self.assertNotIn(".backup", files)


if __name__ == "__main__":
    unittest.main()
