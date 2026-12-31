"""Tests of the AI Quality Pack: the formatter hook changes only what follows the formatter, and an install that git ignores is visible."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import INST, MEM, PACK, git_init, run  # noqa: E402

HOOK = PACK / "templates/.claude/hooks/format_on_edit.py"
# a formatter for the tests: one space around `=`; it fails for a text with `BROKEN`
FAKE = "import re, sys\nt = sys.stdin.buffer.read()\nsys.exit(1) if b'BROKEN' in t else sys.stdout.buffer.write(re.sub(rb' *= *', b' = ', t))\n"


class Base(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name).resolve() / "repo"
        self.root.mkdir()
        git_init(self.root)

    def commit(self, **files):
        for name, text in files.items():
            (self.root / name.replace("__", ".")).write_bytes(text.encode("utf-8"))
        for args in (["add", "-A"], ["commit", "-qm", "x"]):
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "core.autocrlf=false", *args], cwd=self.root,
                           check=True, capture_output=True)


class FormatterTests(Base):
    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location("format_on_edit", HOOK)
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        fake = Path(self._dir.name) / "fake.py"
        fake.write_text(FAKE, encoding="utf-8")
        self.mod.formatter = lambda path: ([sys.executable, str(fake)], None)

    def edit(self, name, text):
        path = self.root / name
        path.write_bytes(text.encode("utf-8"))
        self.mod.format_file(str(path))
        return path.read_bytes().decode("utf-8")

    def test_a_file_that_did_not_follow_the_format_stays(self):
        self.commit(old__go="a=1\nb=2\n", good__go="a = 1\n")
        self.assertEqual(self.edit("old.go", "a=1\nb=2\nc=3\n"), "a=1\nb=2\nc=3\n")
        self.assertEqual(self.edit("good.go", "a = 1\nc=3\n"), "a = 1\nc = 3\n")
        self.assertEqual(self.edit("new.go", "c=3\n"), "c = 3\n")                     # a new file

    def test_line_ends_and_a_failed_formatter(self):
        self.commit(good__go="a = 1\r\n", bad__go="BROKEN = 1\n")
        self.assertEqual(self.edit("good.go", "a = 1\r\nc=3\r\n"), "a = 1\r\nc = 3\r\n")
        self.assertEqual(self.edit("good.go", "a = 1\nBROKEN=3\n"), "a = 1\nBROKEN=3\n")
        self.assertEqual(self.edit("bad.go", "a=1\n"), "a=1\n")                       # not known: no change

    def test_the_rust_edition_of_the_workspace(self):
        (self.root / "Cargo.toml").write_text('[workspace.package]\nedition = "2021"\n', encoding="utf-8")
        crate = self.root / "crates/a/src"
        crate.mkdir(parents=True)
        (self.root / "crates/a/Cargo.toml").write_text('[package]\nedition.workspace = true\n', encoding="utf-8")
        self.assertEqual(self.mod.rust_edition(str(crate / "lib.rs")), ["--edition", "2021"])

    def test_rust_child_modules_do_not_change(self):
        if not shutil.which("rustfmt") or subprocess.run(["rustfmt", "--version"], capture_output=True).returncode:
            self.skipTest("no rustfmt")
        (self.root / "Cargo.toml").write_text('[package]\nname = "a"\nedition = "2021"\n', encoding="utf-8")
        self.commit(lib__rs="mod b;\n", b__rs="fn  b(){}\n")
        (self.root / "lib.rs").write_text("mod b;\nasync  fn a(){}\n", encoding="utf-8")
        data = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(self.root / "lib.rs")}, "cwd": str(self.root)})
        self.assertEqual(run([HOOK], self.root, stdin=data, env={"CLAUDE_PROJECT_DIR": str(self.root)}).returncode, 0)
        self.assertEqual((self.root / "lib.rs").read_text(encoding="utf-8"), "mod b;\nasync fn a() {}\n")
        self.assertEqual((self.root / "b.rs").read_text(encoding="utf-8"), "fn  b(){}\n")

    def test_prettier_runs_without_npx(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("no node")
        script = self.root / "node_modules/prettier/bin/prettier.cjs"
        script.parent.mkdir(parents=True)
        script.write_text("let t='';process.stdin.on('data',d=>t+=d).on('end',()=>process.stdout.write(t.replace(/ *= */g,' = ')))\n", encoding="utf-8")
        (self.root / "a.js").write_bytes(b"a=1\n")
        data = json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(self.root / "a.js")}, "cwd": str(self.root)})
        run([HOOK], self.root, stdin=data, env={"CLAUDE_PROJECT_DIR": str(self.root)})
        self.assertEqual((self.root / "a.js").read_bytes(), b"a = 1\n")


class InstallTests(Base):
    def install(self, *flags):
        r = run([INST, "project", self.root, "--no-upstream", "--profile", "none", *flags], self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_a_removed_hook_stays_out(self):
        self.install("--with-guard")
        path = self.root / ".claude/settings.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["hooks"]["PostToolUse"]
        path.write_text(json.dumps(data), encoding="utf-8")
        out = self.install("--upgrade", "--with-guard")
        self.assertIn("the PostToolUse hook of the pack is not in", out)
        hooks = json.loads(path.read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(sorted(hooks), ["PreToolUse", "SessionStart"])
        path.unlink()                                                            # no settings at all: the full set
        self.install()
        self.assertEqual(sorted(json.loads(path.read_text(encoding="utf-8"))["hooks"]), ["PostToolUse", "SessionStart"])

    def test_an_upgrade_does_not_stop_at_a_character_that_the_output_cannot_show(self):
        self.install()
        r = subprocess.run([sys.executable, str(INST), "project", str(self.root), "--no-upstream", "--profile", "none", "--upgrade"],
                           cwd=self.root, capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"upgrade:", r.stdout)

    def test_an_ignored_install_gives_a_warning(self):
        (self.root / ".git/info").mkdir(exist_ok=True)
        (self.root / ".git/info/exclude").write_text(".claude/\n", encoding="utf-8")
        self.assertIn("WARNING: git ignores files of the pack", self.install("--dry-run"))
        out = self.install()
        self.assertIn(".claude/settings.json (rule: .git/info/exclude:1:.claude/)", out)
        self.assertNotIn("AGENTS.md (rule", out)
        doctor = [MEM, "doctor"]
        self.assertIn("git ignores .claude/settings.json", run(doctor, self.root).stdout)
        subprocess.run(["git", "add", "-f", ".claude/settings.json"], cwd=self.root, check=True, capture_output=True)
        self.assertNotIn("git ignores", self.install())                          # a file in git is not ignored
        self.assertNotIn("git ignores", run(doctor, self.root).stdout)


if __name__ == "__main__":
    unittest.main()
