"""Tests of the AI Quality Pack: install.py: project and global installs, uninstall, releases and the core everywhere."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import EVAL, INST, PACK, git_init, run  # noqa: E402


class InstallerTests(unittest.TestCase):
    def test_project_install_idempotent_and_merges_settings(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            git_init(root)
            (root / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
            (root / ".claude").mkdir()
            (root / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}, "model": "x"}), encoding="utf-8")
            r1 = run([INST, "project", root, "--no-upstream"], root)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            s = json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))
            self.assertIn("Stop", s["hooks"])
            self.assertIn("SessionStart", s["hooks"])
            self.assertEqual(s["model"], "x")
            self.assertIn("uv run pytest", (root / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertTrue((root / ".claude" / "skills" / "evaluator" / "SKILL.md").exists())
            self.assertTrue((root / ".agent-memory" / "tasks.jsonl").exists())
            r2 = run([INST, "project", root, "--no-upstream"], root)
            self.assertEqual(r2.returncode, 0)
            self.assertNotIn("added:", r2.stdout)
            s2 = json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(len(s2["hooks"]["SessionStart"]), 1)

    def test_upgrade_backs_up(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            git_init(root)
            run([INST, "project", root, "--no-upstream", "--profile", "none"], root)
            r = run([INST, "project", root, "--no-upstream", "--upgrade", "--profile", "none"], root)
            self.assertIn("upgrade:", r.stdout)
            self.assertTrue(any((root / ".agents" / "skills" / ".backup").iterdir()))

    def test_upgrade_also_updates_a_copy_of_the_skills(self):
        """Windows without symlinks: .claude/skills and a --link folder are copies, and Claude Code reads the copy."""
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            git_init(root)
            args = [INST, "project", root, "--profile", "none", "--link", ".other/skills"]
            self.assertEqual(run(args, root).returncode, 0)
            real = root / ".agents" / "skills"
            copies = [root / ".claude" / "skills", root / ".other" / "skills"]
            for copy in copies:
                if copy.is_symlink():
                    copy.unlink()
                    shutil.copytree(real, copy)
                (copy / "evaluator" / "SKILL.md").write_text("old", encoding="utf-8")
                (copy / "my-skill").mkdir()
            self.assertEqual(run(args, root).returncode, 0)
            for copy in copies:  # without --upgrade nothing is replaced
                self.assertEqual((copy / "evaluator" / "SKILL.md").read_text(encoding="utf-8"), "old")
            result = run([*args, "--upgrade"], root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("use --upgrade", result.stdout)
            for copy in copies:
                self.assertEqual((copy / "evaluator" / "SKILL.md").read_bytes(), (real / "evaluator" / "SKILL.md").read_bytes())
                self.assertEqual([p.read_text(encoding="utf-8") for p in copy.glob(".backup/*/evaluator/SKILL.md")], ["old"])
                self.assertTrue((copy / "my-skill").is_dir())

    def test_the_wrong_folder_is_refused(self):
        # `install.py project . --upgrade` in a folder of downloads made a new install there
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            base = [INST, "project", root, "--no-upstream", "--profile", "none"]
            for flags, text in (([], "not in a git repository"), (["--dry-run"], "not in a git repository"),
                                (["--upgrade"], "not installed"), (["--upgrade", "--with-guard"], "not installed")):
                r = run(base + flags, root)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(text, r.stderr)
                self.assertEqual(list(root.iterdir()), [])
            self.assertEqual(run([*base, "--force", "--dry-run"], root).returncode, 0)
            git_init(root)
            (root / ".agent-memory").mkdir()                             # the memory alone is not an install
            self.assertIn("not installed", run([*base, "--upgrade"], root).stderr)
            sub = root / "packages/app"                                  # a folder of a larger repository
            sub.mkdir(parents=True)
            self.assertEqual(run([INST, "project", sub, "--no-upstream", "--profile", "none"], sub).returncode, 0)
            self.assertEqual(run([INST, "project", sub, "--no-upstream", "--profile", "none", "--upgrade"], sub).returncode, 0)

    def test_an_install_without_git_can_still_be_upgraded(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            base = [INST, "project", root, "--no-upstream", "--profile", "none"]
            self.assertEqual(run([*base, "--force"], root).returncode, 0)
            self.assertEqual(run([*base, "--upgrade"], root).returncode, 0)
            self.assertEqual(run(base, root).returncode, 0)


class UninstallTests(unittest.TestCase):
    def _installed(self, t):
        root = Path(t)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
        (root / ".claude").mkdir()
        (root / ".claude/settings.json").write_text(json.dumps({
            "permissions": {"deny": ["Read(./.env)"]},
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}}), encoding="utf-8")
        r = run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-stop-gate", "--with-ci"], root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return root

    def test_uninstall_removes_what_the_pack_installed_and_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._installed(t)
            self.assertTrue((root / ".agents/skills/long-horizon/SKILL.md").exists())
            r = run([INST, "uninstall", root, "--dry-run"], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("[dry-run] removed:", r.stdout)
            self.assertTrue((root / ".agents/skills/long-horizon/SKILL.md").exists())  # a dry run changes nothing
            r = run([INST, "uninstall", root], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for gone in (".agents", ".claude/skills", ".claude/agents", ".claude/hooks", ".github", "CLAUDE.md"):
                self.assertFalse((root / gone).exists() or (root / gone).is_symlink(), gone)
            settings = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings["permissions"], {"deny": ["Read(./.env)"]})
            self.assertEqual(settings["hooks"], {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]})
            self.assertTrue((root / "AGENTS.md").exists())
            self.assertTrue((root / ".agent-memory").is_dir())
            self.assertIn("--purge-memory removes it", r.stdout)
            r = run([INST, "uninstall", root, "--purge-memory"], root)  # a second run finds nothing more of the pack
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse((root / ".agent-memory").exists())

    def test_uninstall_keeps_a_pack_file_that_the_user_changed(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._installed(t)
            evaluator = root / ".claude/agents/evaluator.md"
            evaluator.write_text(evaluator.read_text(encoding="utf-8") + "\nOur team rule.\n", encoding="utf-8")
            (root / ".agents/skills/evaluator/notes.md").write_text("ours\n", encoding="utf-8")
            r = run([INST, "uninstall", root], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(evaluator.exists())
            self.assertTrue((root / ".agents/skills/evaluator/notes.md").exists())
            self.assertFalse((root / ".agents/skills/long-horizon").exists())
            self.assertEqual(r.stdout.count("kept (differs from the pack's copy"), 2)
            r = run([INST, "uninstall", root, "--force"], root)
            self.assertFalse(evaluator.exists())
            self.assertFalse((root / ".agents").exists())

    def test_uninstall_removes_the_settings_file_that_only_the_pack_wrote(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            self.assertEqual(run([INST, "project", root, "--no-upstream", "--profile", "none"], root).returncode, 0)
            self.assertTrue((root / ".claude/settings.json").exists())
            self.assertEqual(run([INST, "uninstall", root], root).returncode, 0)
            self.assertFalse((root / ".claude").exists())


class ReleaseTests(unittest.TestCase):
    def test_one_version_in_the_manifests_the_readme_and_the_changelog(self):
        plugin = json.loads((PACK / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
        agy = json.loads((PACK / "templates/antigravity/plugin.json").read_text(encoding="utf-8"))["version"]
        changelog = re.search(r"(?m)^## (\d+\.\d+\.\d+) ", (PACK / "CHANGELOG.md").read_text(encoding="utf-8")).group(1)
        readme = re.search(r"Status: v(\d+\.\d+\.\d+)", (PACK / "README.md").read_text(encoding="utf-8")).group(1)
        self.assertEqual({plugin, agy, changelog, readme}, {plugin})

    def test_judge_reads_the_cost_from_a_json_list_of_events(self):
        events = [{"type": "system"}, {"type": "assistant", "message": {"content": "VERDICT: PASS"}},
                  {"type": "result", "result": "VERDICT: PASS", "total_cost_usd": 0.0125, "num_turns": 3}]
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            self.assertEqual(run([INST, "project", root, "--no-upstream", "--profile", "none"], root).returncode, 0)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "i"], cwd=root, check=True, capture_output=True)
            (root / "judge.py").write_text("print(%r)\n" % json.dumps(events), encoding="utf-8")
            (root / "cases.jsonl").write_text(json.dumps({"id": "a", "label": "correct", "prompt": "p"}) + "\n"
                                              + json.dumps({"id": "b", "label": "wrong", "prompt": "p"}) + "\n", encoding="utf-8")
            py = sys.executable.replace("\\", "/")
            r = run([EVAL, "judge", "--cases", "cases.jsonl", "--judge-cmd", f'"{py}" "{(root / "judge.py").as_posix()}"'], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("cost:                   $0.03 for 2 of 2 runs", r.stdout)
            report = json.loads(sorted((root / ".agent-memory/evals/results").glob("*-judge.json"))[-1].read_text(encoding="utf-8"))
            self.assertEqual([row["cost_usd"] for row in report["rows"]], [0.0125, 0.0125])


class CoreEverywhereTests(unittest.TestCase):
    """The core is the default in each way to install: the Claude Code plugin and the global Antigravity install."""

    def test_the_plugin_marketplace_entry_names_the_core_skills(self):
        entry = json.loads((PACK / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))["plugins"][0]
        self.assertEqual(entry["source"], "./")  # with the marketplace root as source, only the listed skills load
        self.assertEqual(entry["skills"], ["./skills/long-horizon", "./skills/evaluator", "./skills/plan-before-code"])
        installer = INST.read_text(encoding="utf-8")
        self.assertIn('CORE_SKILLS = ("long-horizon", "evaluator", "plan-before-code")', installer)  # the same core
        for path in entry["skills"]:
            self.assertTrue((PACK / path / "SKILL.md").is_file(), path)

    def test_global_upgrade_replaces_the_readme_and_license_of_the_antigravity_plugin(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "USERPROFILE": home}
            self.assertEqual(run([INST, "global"], home, env=env).returncode, 0)
            plugin = Path(home) / ".gemini/config/plugins/ai-quality-pack"
            for doc in ("README.md", "LICENSE"):
                (plugin / doc).write_text("an older copy\n", encoding="utf-8")
            run([INST, "global"], home, env=env)
            self.assertEqual((plugin / "LICENSE").read_text(encoding="utf-8"), "an older copy\n")  # never without --upgrade
            dry = run([INST, "global", "--upgrade", "--dry-run"], home, env=env)   # says it, and changes nothing
            self.assertIn("upgrade: " + str(plugin / "LICENSE"), dry.stdout)
            self.assertEqual((plugin / "LICENSE").read_text(encoding="utf-8"), "an older copy\n")
            self.assertEqual(run([INST, "global", "--upgrade"], home, env=env).returncode, 0)
            for doc in ("README.md", "LICENSE"):
                self.assertEqual((plugin / doc).read_bytes(), (PACK / doc).read_bytes(), doc)

    def test_global_install_of_the_core_writes_rules_without_skills_that_are_missing(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "USERPROFILE": home}
            self.assertEqual(run([INST, "global"], home, env=env).returncode, 0)
            plugin = Path(home) / ".gemini/config/plugins/ai-quality-pack"
            rules = (plugin / "rules/AGENTS.md").read_text(encoding="utf-8")
            self.assertNotIn("learn-from-mistakes", rules)
            self.assertIn("Never weaken, skip, or delete tests", rules)
            self.assertEqual(sorted(p.name for p in (plugin / "skills").iterdir()), ["evaluator", "long-horizon", "plan-before-code"])
            self.assertEqual(run([INST, "uninstall", "--global"], home, env=env).returncode, 0)
            self.assertFalse((plugin / "rules/AGENTS.md").exists())
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "USERPROFILE": home}
            self.assertEqual(run([INST, "global", "--full", "--no-upstream"], home, env=env).returncode, 0)
            rules = (Path(home) / ".gemini/config/plugins/ai-quality-pack/rules/AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("learn-from-mistakes", rules)


class GuardedGateFileTests(unittest.TestCase):
    def test_a_new_install_with_the_guard_blocks_test_and_spec_changes(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            (root / "pyproject.toml").write_text("[project]\nname = 'x'\nversion = '0'\n", encoding="utf-8")
            r = run([INST, "project", root, "--no-upstream", "--profile", "python", "--with-guard"], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            cfg = json.loads((root / ".agent-memory/gate.json").read_text(encoding="utf-8"))
            self.assertIs(cfg.get("block_test_changes"), True)
            self.assertIs(cfg.get("block_spec_changes"), True)
            self.assertNotIn("specs", cfg)  # the project lists its spec files

    def test_run_parallel_refuses_a_module_name_that_does_not_exist(self):
        # A wrong name must not give "0 tests, OK": that reads as a pass.
        r = run([PACK / "tests/run_parallel.py", "test_no_such_module"], PACK)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("no such test module: test_no_such_module", r.stderr)


if __name__ == "__main__":
    unittest.main()
