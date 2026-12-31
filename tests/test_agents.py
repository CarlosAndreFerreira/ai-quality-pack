"""Tests of the AI Quality Pack: the plugins and the adapters for other agents (Claude Code plugin, Codex, OpenCode, Antigravity)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import INST, MEM, NO_CLAUDE, PACK, run  # noqa: E402


class PluginTests(unittest.TestCase):
    """The repository as a Claude Code plugin and marketplace."""

    def test_manifests_name_files_that_exist(self):
        plugin = json.loads((PACK / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertRegex(plugin["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertFalse(plugin["name"].startswith(("claude-", "anthropic-")))
        self.assertNotIn("agents", plugin)  # root agents/ directory is auto-discovered by Claude Code
        for name in ("evaluator.md", "criteria.md", "triage.md"):
            text = (PACK / "agents" / name).read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n") and "\nname: " in text and "\ndescription: " in text, name)
        for name in ("init.md", "review.md", "evidence.md", "doctor.md"):
            text = (PACK / "commands" / name).read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n") and "\ndescription: " in text, name)
        market = json.loads((PACK / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(market["owner"]["name"], plugin["author"]["name"])
        self.assertEqual([(p["name"], p["source"]) for p in market["plugins"]], [(plugin["name"], "./")])
        self.assertFalse((PACK / "CLAUDE.md").exists())  # a CLAUDE.md at a plugin root is not loaded
        hooks = json.loads((PACK / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(sorted(hooks), ["PostToolUse", "PreToolUse", "SessionStart", "Stop"])
        launcher = (PACK / "bin/aqp-hook").read_text(encoding="utf-8")
        dispatcher = (PACK / "hooks/aqp_hook.py").read_text(encoding="utf-8")
        for event, entries in hooks.items():
            command = entries[0]["hooks"][0]["command"]
            self.assertTrue(command.startswith('"${CLAUDE_PLUGIN_ROOT}"/bin/aqp-hook '), command)
            ev = command.split()[-1]
            self.assertIn(ev, launcher)
            self.assertIn(f'"{ev}":', dispatcher)
        for rel in re.findall(r'"(skills/[^"]+|templates/[^"]+)"', dispatcher):
            self.assertTrue((PACK / rel).is_file(), rel)
        for name in ("aqp-hook", "aqp-memory"):
            raw = (PACK / "bin" / name).read_bytes()
            self.assertTrue(raw.startswith(b"#!/bin/sh\n"), name)
            self.assertTrue((PACK / "bin" / f"{name}.cmd").is_file(), f"{name}.cmd")

    def test_plugin_hooks_python_dispatcher_cross_platform(self):
        dispatcher = PACK / "hooks/aqp_hook.py"
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
            # guard is silent outside a project with .agent-memory/
            guard_in = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": ".agent-memory/gate.json"}})
            self.assertEqual(run([dispatcher, "guard"], root, stdin=guard_in, env=env).returncode, 0)
            self.assertEqual(run([MEM, "init"], root).returncode, 0)
            r = run([dispatcher, "start"], root, stdin="{}", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("# Session start digest", r.stdout)
            # guard blocks protected edits once .agent-memory/ exists, unless disabled in config.json
            r = run([dispatcher, "guard"], root, stdin=guard_in, env=env)
            self.assertEqual(r.returncode, 2, r.stderr)
            (root / ".agent-memory/config.json").write_text(json.dumps({"guard": False}), encoding="utf-8")
            self.assertEqual(run([dispatcher, "guard"], root, stdin=guard_in, env=env).returncode, 0)
            (root / ".agent-memory/config.json").unlink()
            # the `init` command: the agent writes a proposal, and the guard blocks each way to the gate file itself
            init_cmd = (PACK / "commands/init.md").read_text(encoding="utf-8")
            self.assertIn(".agent-memory/gate.proposed.json", init_cmd)
            self.assertIn("Do not write `.agent-memory/gate.json` yourself", init_cmd)
            guard = lambda tool, **args: run([dispatcher, "guard"], root, stdin=json.dumps({"tool_name": tool, "tool_input": args}), env=env).returncode
            self.assertEqual(guard("Write", file_path=".agent-memory/gate.proposed.json", content="{}"), 0)
            self.assertEqual(guard("Write", file_path=".agent-memory/gate.json", content="{}"), 2)
            self.assertEqual(guard("Bash", command="mv .agent-memory/gate.proposed.json .agent-memory/gate.json"), 2)
            # stop blocks when gate fails, and format exits 0
            py = sys.executable
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{py}" -c "import sys; sys.exit(1)"']}), encoding="utf-8")
            self.assertEqual(run([dispatcher, "format"], root, stdin="{}", env=env).returncode, 0)
            self.assertEqual(run([dispatcher, "stop"], root, stdin="{}", env=env).returncode, 2)
            self.assertEqual(run([dispatcher, "nonsense"], root, stdin="{}", env=env).returncode, 1)
            # yields silently when the project has install.py hooks configured in .claude/settings.json
            self.assertEqual(run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-stop-gate", "--with-guard"], root).returncode, 0)
            self.assertEqual(run([dispatcher, "start"], root, stdin="{}", env=env).stdout, "")
            self.assertEqual(run([dispatcher, "guard"], root, stdin=guard_in, env=env).returncode, 0)
            self.assertEqual(run([dispatcher, "stop"], root, stdin="{}", env=env).returncode, 0)

    @unittest.skipIf(os.name == "nt", "the launchers are POSIX shell scripts")
    def test_plugin_hooks_run_from_the_plugin_and_yield_to_a_project_install(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), CLAUDE_PLUGIN_ROOT=str(PACK))
            sh = lambda *args, stdin="{}": subprocess.run(["sh", *map(str, args)], cwd=root, env=env, input=stdin,
                                                          capture_output=True, text=True)
            r = sh(PACK / "bin/aqp-memory", "init")
            self.assertEqual(r.returncode, 0, r.stderr)
            r = sh(PACK / "bin/aqp-hook", "start")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("# Session start digest", r.stdout)
            self.assertIn("run `aqp-memory` in its place", r.stdout)
            r = sh(PACK / "bin/aqp-hook", "stop")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)  # memory without a gate file: nothing would be checked
            self.assertIn("no .agent-memory/gate.json", r.stderr)
            py = sys.executable
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{py}" -c "import sys; sys.exit(1)"']}), encoding="utf-8")
            r = sh(PACK / "bin/aqp-hook", "stop")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)  # the gate is red: the agent may not stop
            self.assertIn("Completion gate failed", r.stderr)
            self.assertEqual(sh(PACK / "bin/aqp-hook", "nonsense").returncode, 1)
            # a project with the pack's own install keeps its hooks; the plugin's copies stay silent
            self.assertEqual(run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-stop-gate"], root).returncode, 0)
            r = sh(PACK / "bin/aqp-hook", "start")
            self.assertEqual((r.returncode, r.stdout), (0, ""))
            self.assertEqual(sh(PACK / "bin/aqp-hook", "stop").returncode, 0)

    @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
    def test_plugin_launchers_skip_a_python3_that_is_on_path_and_does_not_run(self):
        # On Windows, `python3` can be the Microsoft Store alias: `command -v` finds it, and it exits with an error.
        with tempfile.TemporaryDirectory() as t:
            root, fake = Path(t) / "repo", Path(t) / "fakebin"
            root.mkdir()
            fake.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            (fake / "python3").write_bytes(b"#!/bin/sh\necho 'Python was not found' >&2\nexit 49\n")
            real = Path(sys.executable).as_posix()
            (fake / "python").write_bytes(f'#!/bin/sh\nexec "{real}" "$@"\n'.encode("utf-8"))
            for name in ("python3", "python"):
                os.chmod(fake / name, 0o755)
            env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), CLAUDE_PLUGIN_ROOT=str(PACK),
                       PATH=str(fake) + os.pathsep + os.environ.get("PATH", ""))
            sh = lambda *args: subprocess.run(["sh", *[Path(a).as_posix() if isinstance(a, Path) else a for a in args]], cwd=root, env=env,
                                              input="{}", capture_output=True, text=True)
            r = sh(PACK / "bin/aqp-memory", "init")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((root / ".agent-memory").is_dir())
            r = sh(PACK / "bin/aqp-hook", "start")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("# Session start digest", r.stdout)
            (fake / "python").unlink()                                 # no Python that runs: the launcher says so
            env["PATH"] = str(fake)
            r = subprocess.run([shutil.which("sh"), (PACK / "bin/aqp-hook").as_posix(), "start"], cwd=root, env=env, input="{}",
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("no python3 or python on PATH that runs", r.stderr)

    def test_windows_cmd_launchers_probe_execution_and_avoid_parenthesized_errorlevel(self):
        for name in ("aqp-hook.cmd", "aqp-memory.cmd"):
            text = (PACK / "bin" / name).read_text(encoding="utf-8")
            for probe in ('call python3 -c "import sys"', 'call python -c "import sys"', 'call py -3 -c "import sys"'):
                self.assertIn(probe, text, name)
            self.assertNotIn("where python", text.lower(), name)
            self.assertIsNone(re.search(r"\([^)]*%errorlevel%[^)]*\)", text, re.I), name)
            for label in (":use_python3", ":use_python", ":use_py"):
                self.assertIn(label, text, name)

    @unittest.skipUnless(os.name == "nt", "Windows .cmd launchers")
    def test_windows_cmd_launchers_skip_store_stubs_and_propagate_exit_codes(self):
        with tempfile.TemporaryDirectory() as t:
            root, fake = Path(t) / "repo", Path(t) / "fakebin"
            root.mkdir()
            fake.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            (fake / "python3.cmd").write_text("@echo off\r\necho Python was not found 1>&2\r\nexit /b 49\r\n", encoding="utf-8")
            (fake / "python.cmd").write_text("@echo off\r\necho Python was not found 1>&2\r\nexit /b 9009\r\n", encoding="utf-8")
            (fake / "py.cmd").write_text(
                f'@echo off\r\nif "%~1"=="-3" shift\r\n"{sys.executable}" %1 %2 %3 %4 %5 %6 %7 %8 %9\r\nexit /b %errorlevel%\r\n',
                encoding="utf-8",
            )
            env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), CLAUDE_PLUGIN_ROOT=str(PACK),
                       PATH=str(fake) + os.pathsep + os.environ.get("PATH", ""))
            comspec = os.environ.get("COMSPEC", "cmd")
            cmd = lambda launcher, *args: subprocess.run(
                [comspec, "/c", str(PACK / "bin" / launcher), *args],
                cwd=root, env=env, input="{}", capture_output=True, text=True,
            )
            r = cmd("aqp-memory.cmd", "init")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((root / ".agent-memory").is_dir())
            r = cmd("aqp-hook.cmd", "start")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("# Session start digest", r.stdout)
            r = cmd("aqp-hook.cmd", "stop")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)  # block exit code must not be swallowed inside if (...)
            self.assertIn("no .agent-memory/gate.json", r.stderr)
            (fake / "py.cmd").unlink()
            env["PATH"] = str(fake)
            r = cmd("aqp-hook.cmd", "start")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("no python3, python or py on PATH that runs", r.stderr)

    def test_doctor_names_the_plugin_install(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            run([MEM, "init"], root)
            out = run([MEM, "doctor"], root).stdout
            self.assertIn("no hook is installed in this project, and doctor cannot see if one runs", out)
            self.assertIn(PACK.as_posix(), out)
            self.assertNotIn("hooks are not installed", out)


class OtherAgentsTests(unittest.TestCase):
    """Codex (`.codex/hooks.json`) and OpenCode (`.opencode/`): the same scripts, without the Claude Code variables."""

    def _repo(self, t, *flags):
        root = Path(t)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init"], cwd=root, check=True)
        r = run([INST, "project", root, "--no-upstream", "--profile", "none", *flags], root)
        self.assertEqual(r.returncode, 0, r.stderr)
        py = sys.executable.replace("\\", "/")
        gate = {"commands": [f'"{py}" -c "import os,sys; sys.exit(0 if os.path.exists(\'ok.flag\') else 1)"']}
        (root / ".agent-memory/gate.json").write_text(json.dumps(gate), encoding="utf-8")
        return root, r.stdout

    def _guard(self, root, tool, args, cwd=None):
        data = {"tool_name": tool, "tool_input": args, "cwd": str(cwd or root)}
        return run([root / ".claude/hooks/guard_pack_files.py"], cwd or root, stdin=json.dumps(data), env=NO_CLAUDE)

    def test_codex_hooks_file_is_merged_and_removed(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / ".codex").mkdir()
            mine = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}, "other": 1}
            (root / ".codex/hooks.json").write_text(json.dumps(mine), encoding="utf-8")
            root, out = self._repo(t, "--with-codex")
            hooks = json.loads((root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]
            self.assertEqual(sorted(hooks), ["PostToolUse", "SessionStart", "Stop"])
            self.assertEqual(len(hooks["Stop"]), 1)  # no Stop gate without --with-stop-gate: only the user's hook
            self.assertNotIn("PreToolUse", hooks)
            start = hooks["SessionStart"][0]["hooks"][0]["command"]
            self.assertIn('"$(git rev-parse --show-toplevel)"/.agents/skills/long-horizon/scripts/memory.py start', start)
            self.assertEqual(hooks["PostToolUse"][0]["matcher"], "apply_patch|Edit|Write")
            self.assertIn("/hooks", out)  # Codex asks the user to trust project hooks
            run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-codex", "--with-stop-gate", "--with-guard"], root)
            run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-codex", "--with-stop-gate", "--with-guard"], root)
            hooks = json.loads((root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]
            self.assertEqual([len(hooks[e]) for e in ("SessionStart", "PostToolUse", "Stop", "PreToolUse")], [1, 1, 2, 1])
            self.assertIn("gate_on_stop.py", hooks["Stop"][1]["hooks"][0]["command"])
            self.assertEqual(hooks["PreToolUse"][0]["matcher"], "Bash|apply_patch|Edit|Write")
            run([INST, "uninstall", root], root)
            self.assertEqual(json.loads((root / ".codex/hooks.json").read_text(encoding="utf-8")), mine)

    @unittest.skipIf(os.name == "nt", "the Codex hook commands need a POSIX shell")
    def test_codex_stop_command_blocks_from_a_subfolder_without_claude_variables(self):
        with tempfile.TemporaryDirectory() as t:
            root, _ = self._repo(t, "--with-codex", "--with-stop-gate")
            sub = root / "src" / "deep"
            sub.mkdir(parents=True)
            hooks = json.loads((root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]
            command = hooks["Stop"][0]["hooks"][0]["command"].replace("python3", f'"{sys.executable}"', 1)
            env = dict(os.environ, PYTHONIOENCODING="utf-8", **NO_CLAUDE)
            payload = json.dumps({"session_id": "cx-1", "cwd": str(sub), "stop_hook_active": False, "model": "gpt-x"})
            r = subprocess.run(command, shell=True, cwd=sub, input=payload, capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)  # Codex continues the agent with this text
            self.assertIn("Completion gate failed", r.stderr)
            events = [json.loads(l) for l in (root / ".agent-memory/events.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([(e["ev"], e["session"]) for e in events], [("gate", "cx-1"), ("stop", "cx-1")])
            (root / "ok.flag").write_text("1", encoding="utf-8")
            r = subprocess.run(command, shell=True, cwd=sub, input=payload, capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            # memory.py finds the project from a subfolder also, as the SessionStart command starts it
            self.assertIn("<project-memory", run([MEM, "start"], sub, stdin="{}", env=NO_CLAUDE).stdout)

    def test_guard_reads_the_arguments_of_codex_and_opencode_tools(self):
        with tempfile.TemporaryDirectory() as t:
            root, _ = self._repo(t, "--with-guard")
            patch = "*** Begin Patch\n*** Update File: {}\n@@\n-a\n+b\n*** End Patch\n"
            blocked = [
                ("apply_patch", {"command": patch.format(".agent-memory/gate.json")}),          # Codex
                ("apply_patch", {"command": "*** Begin Patch\n*** Delete File: .codex/hooks.json\n*** End Patch\n"}),
                ("apply_patch", {"command": "*** Begin Patch\n*** Update File: a.py\n*** Move to: .agents/skills/x.py\n*** End Patch\n"}),
                ("Bash", {"command": "rm .codex/hooks.json"}),
                ("write", {"path": ".opencode/plugins/x.js", "content": "1"}),                   # OpenCode
                ("edit", {"filePath": str(root / ".opencode/ai-quality-pack.json")}),
                ("shell", {"command": "echo '{}' > .agent-memory/gate.json"}),
                ("patch", {"patchText": patch.format(".claude/hooks/gate_on_stop.py")}),
            ]
            for tool, args in blocked:
                r = self._guard(root, tool, args)
                self.assertEqual(r.returncode, 2, f"{tool} {args} -> {r.stdout}{r.stderr}")
                self.assertIn("Blocked", r.stderr)
            allowed = [
                ("apply_patch", {"command": patch.format("src/app.py")}),
                ("write", {"path": "notes.py", "content": "x"}),
                ("shell", {"command": "python3 .agents/skills/long-horizon/scripts/memory.py gate 2>&1"}),
                ("read", {"path": ".agent-memory/gate.json"}),  # a tool that changes nothing
                ("grep", {"path": ".opencode", "pattern": "x"}),
            ]
            for tool, args in allowed:
                self.assertEqual(self._guard(root, tool, args).returncode, 0, f"{tool} {args}")
            sub = root / "pkg"
            sub.mkdir()  # the session is in a subfolder: a relative path is still found under the project
            self.assertEqual(self._guard(root, "shell", {"command": "rm ../.agent-memory/gate.json"}, cwd=sub).returncode, 2)

    def test_formatter_finds_the_files_of_each_agent(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("format_on_edit", PACK / "templates/.claude/hooks/format_on_edit.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as t:
            for name in ("a.py", "b.py", "c.py"):
                Path(t, name).write_text("x=1\n", encoding="utf-8")
            patch = "*** Begin Patch\n*** Update File: a.py\n@@\n*** Add File: b.py\n+x\n*** Delete File: gone.py\n*** End Patch\n"
            names = lambda args: [os.path.basename(p) for p in mod.edited_files(args, t)]
            self.assertEqual(names({"command": patch}), ["a.py", "b.py"])           # Codex
            self.assertEqual(names({"file_path": str(Path(t, "c.py"))}), ["c.py"])  # Claude Code
            self.assertEqual(names({"path": "c.py", "content": "x"}), ["c.py"])     # OpenCode
            self.assertEqual(names({"command": "ls -la"}), [])

    def test_opencode_files_are_installed_and_removed(self):
        with tempfile.TemporaryDirectory() as t:
            root, out = self._repo(t, "--with-opencode")
            oc = root / ".opencode"
            self.assertEqual((oc / "plugins/ai-quality-pack.js").read_bytes(), (PACK / "templates/opencode/ai-quality-pack.js").read_bytes())
            self.assertEqual(json.loads((oc / "ai-quality-pack.json").read_text(encoding="utf-8")), {"stop_gate": False, "guard": False})
            agent = (oc / "agents/evaluator.md").read_text(encoding="utf-8")
            self.assertTrue(agent.startswith("---\ndescription: Skeptical, independent evaluator."), agent[:80])
            self.assertIn("\nmode: subagent\n---\n", agent)
            self.assertNotIn("\ntools:", agent.split("\n---\n")[0])  # OpenCode 2 has no `tools` field
            self.assertIn("gated-run", out)
            run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-opencode", "--with-stop-gate", "--with-guard"], root)
            self.assertEqual(json.loads((oc / "ai-quality-pack.json").read_text(encoding="utf-8")), {"stop_gate": True, "guard": True})
            run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-opencode"], root)  # options stay on
            self.assertEqual(json.loads((oc / "ai-quality-pack.json").read_text(encoding="utf-8")), {"stop_gate": True, "guard": True})
            (oc / "agents/triage.md").write_text("mine\n", encoding="utf-8")
            run([INST, "uninstall", root], root)
            self.assertEqual(sorted(p.name for p in oc.rglob("*") if p.is_file()), ["triage.md"])  # a changed file stays

    def test_opencode_plugin_is_valid_javascript_and_names_the_scripts_that_exist(self):
        import shutil
        text = (PACK / "templates/opencode/ai-quality-pack.js").read_text(encoding="utf-8")
        for script in ("format_on_edit.py", "guard_pack_files.py", "gate_on_stop.py"):
            self.assertIn(script, text)
            self.assertTrue((PACK / "templates/.claude/hooks" / script).is_file())
        self.assertIn('".agents/skills/long-horizon/scripts/memory.py"', text)
        if shutil.which("node"):
            r = subprocess.run(["node", "--check", str(PACK / "templates/opencode/ai-quality-pack.js")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


class AntigravityPluginTests(unittest.TestCase):
    """Native Antigravity plugin installation, legacy deduplication, and hook translation."""

    def test_global_install_avoids_duplicate_skills_and_cleans_legacy_on_upgrade(self):
        import shutil
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "USERPROFILE": home}
            legacy = Path(home) / ".gemini/antigravity-cli/skills"
            (legacy / "evaluator").mkdir(parents=True)
            shutil.copytree(PACK / "skills/evaluator", legacy / "evaluator", dirs_exist_ok=True)
            (legacy / "custom-user-skill").mkdir(parents=True)
            (legacy / "custom-user-skill/SKILL.md").write_text("---\nname: custom-user-skill\n---\n", encoding="utf-8")

            self.assertEqual(run([INST, "global"], home, env=env).returncode, 0)
            plugin = Path(home) / ".gemini/config/plugins/ai-quality-pack"
            self.assertTrue((plugin / "hooks.json").is_file())
            for name in ("aqp_agy_hook.py", "format_on_edit.py", "gate_on_stop.py", "guard_pack_files.py"):
                self.assertTrue((plugin / "hooks" / name).is_file(), name)
            self.assertTrue((legacy / "evaluator").is_dir())  # untouched without --upgrade

            self.assertEqual(run([INST, "global", "--upgrade"], home, env=env).returncode, 0)
            self.assertFalse((legacy / "evaluator").exists())  # legacy pack duplicate removed
            self.assertTrue((legacy / "custom-user-skill/SKILL.md").is_file())  # user skill kept

            self.assertEqual(run([INST, "uninstall", "--global"], home, env=env).returncode, 0)
            self.assertFalse((plugin / "hooks.json").exists())
            self.assertFalse((plugin / "hooks").exists())
            self.assertTrue((legacy / "custom-user-skill/SKILL.md").is_file())

        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "USERPROFILE": home}
            self.assertEqual(run([INST, "global"], home, env=env).returncode, 0)
            self.assertFalse((Path(home) / ".gemini/antigravity-cli/skills").exists())

    def test_antigravity_hook_adapter_translates_all_events(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            home, repo = tmp / "home", tmp / "repo"
            home.mkdir()
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            (repo / "tests").mkdir()
            (repo / "tests/test_app.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

            env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PLUGIN_DATA=str(tmp / "plugin_data"))
            self.assertEqual(run([INST, "global"], home, env=env).returncode, 0)
            agy_hook = home / ".gemini/config/plugins/ai-quality-pack/hooks/aqp_agy_hook.py"

            # silent outside a project with .agent-memory/
            r = run([agy_hook, "start"], repo, stdin=json.dumps({"cwd": str(repo)}), env=env)
            self.assertEqual(json.loads(r.stdout), {})
            r = run([agy_hook, "guard"], repo, stdin=json.dumps({
                "cwd": str(repo), "toolCall": {"name": "edit_file", "args": {"Path": ".agent-memory/gate.json"}},
            }), env=env)
            self.assertEqual(json.loads(r.stdout), {"decision": "allow"})

            # init memory in repo and test SessionStart
            self.assertEqual(run([MEM, "init"], repo).returncode, 0)
            r = run([agy_hook, "start"], repo, stdin=json.dumps({"conversationId": "c1", "workspacePaths": [str(repo)]}), env=env)
            start_out = json.loads(r.stdout)
            self.assertIn("# Session start digest", start_out["injectSteps"][0]["systemMessage"]["systemMessage"])

            # PreToolUse guard: blocks protected paths and tracked test deletions, allows normal edits
            for tc in (
                {"name": "edit_file", "args": {"Path": ".agent-memory/gate.json", "Target": "a", "Replacement": "b"}},
                {"name": "write_file", "args": {"Path": ".gemini/config.json", "Content": "{}"}},
                {"name": "run_command", "args": {"CommandLine": "rm tests/test_app.py"}},
            ):
                res = json.loads(run([agy_hook, "guard"], repo, stdin=json.dumps({"cwd": str(repo), "toolCall": tc}), env=env).stdout)
                self.assertEqual(res["decision"], "deny", tc)
                self.assertTrue(res.get("reason"), tc)
            ok = json.loads(run([agy_hook, "guard"], repo, stdin=json.dumps({
                "cwd": str(repo), "toolCall": {"name": "edit_file", "args": {"Path": "src/app.py", "Target": "a", "Replacement": "b"}},
            }), env=env).stdout)
            self.assertEqual(ok, {"decision": "allow"})

            # PostToolUse format exits cleanly
            fmt = json.loads(run([agy_hook, "format"], repo, stdin=json.dumps({
                "cwd": str(repo), "toolCall": {"name": "edit_file", "args": {"Path": "src/app.py"}},
            }), env=env).stdout)
            self.assertEqual(fmt, {})

            # Stop hook: red gate -> continue; continuationActive -> stops without loop; USER_CANCELED -> {}
            py = sys.executable
            (repo / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{py}" -c "import sys; sys.exit(1)"']}), encoding="utf-8")
            stop1 = json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                "cwd": str(repo), "conversationId": "c1", "terminationReason": "NO_TOOL_CALL", "continuationActive": False,
            }), env=env).stdout)
            self.assertEqual(stop1["decision"], "continue")
            self.assertIn("Completion gate failed", stop1["reason"])
            stop2 = json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                "cwd": str(repo), "conversationId": "c1", "terminationReason": "NO_TOOL_CALL", "continuationActive": True,
            }), env=env).stdout)
            self.assertEqual(stop2, {})
            stop_cancel = json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                "cwd": str(repo), "conversationId": "c1", "terminationReason": "USER_CANCELED", "continuationActive": False,
            }), env=env).stdout)
            self.assertEqual(stop_cancel, {})

    def test_antigravity_stop_hook_does_not_loop_without_continuation_flag(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            home, repo, pdata = tmp / "home", tmp / "repo", tmp / "plugin_data"
            home.mkdir()
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
            self.assertEqual(run([MEM, "init"], repo).returncode, 0)
            before_status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout

            env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PLUGIN_DATA=str(pdata))
            self.assertEqual(run([INST, "global"], home, env=env).returncode, 0)
            agy_hook = home / ".gemini/config/plugins/ai-quality-pack/hooks/aqp_agy_hook.py"
            transcript = tmp / "transcript.jsonl"
            transcript.write_text(json.dumps({
                "step_index": 10, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-11-29T17:00:00Z",
            }) + "\n", encoding="utf-8")

            # Missing gate.json blocks once even when continuationActive stays False on the follow-up stop
            stop1 = json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                "cwd": str(repo), "conversationId": "c-loop", "transcriptPath": str(transcript),
                "terminationReason": "NO_TOOL_CALL", "continuationActive": False, "executionNum": 0,
            }), env=env).stdout)
            self.assertEqual(stop1["decision"], "continue")
            self.assertIn("Nothing was checked", stop1["reason"])
            self.assertTrue((pdata / "agy-stop-state.json").is_file())

            stop2 = json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                "cwd": str(repo), "conversationId": "c-loop", "transcriptPath": str(transcript),
                "terminationReason": "NO_TOOL_CALL", "continuationActive": False, "executionNum": 0,
            }), env=env).stdout)
            self.assertEqual(stop2, {})
            self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout, before_status)

            # A new user turn resets the local stop guard so it blocks once again
            with transcript.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "step_index": 11, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-11-29T17:01:00Z",
                }) + "\n")
            stop3 = json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                "cwd": str(repo), "conversationId": "c-loop", "transcriptPath": str(transcript),
                "terminationReason": "NO_TOOL_CALL", "continuationActive": False, "executionNum": 0,
            }), env=env).stdout)
            self.assertEqual(stop3["decision"], "continue")
            stop4 = json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                "cwd": str(repo), "conversationId": "c-loop", "transcriptPath": str(transcript),
                "terminationReason": "NO_TOOL_CALL", "continuationActive": False, "executionNum": 0,
            }), env=env).stdout)
            self.assertEqual(stop4, {})

            # executionNum is not a continuation flag: the documented example has `executionNum: 1` on a plain stop,
            # so the first stop of a turn with executionNum 1 and a red gate is still blocked, one time
            with transcript.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "step_index": 12, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-11-29T17:02:00Z",
                }) + "\n")
            for exec_num, expected in ((1, "continue"), (2, None)):
                stop_exec = json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                    "cwd": str(repo), "conversationId": "c-loop", "transcriptPath": str(transcript),
                    "terminationReason": "model_stop", "continuationActive": False, "executionNum": exec_num,
                }), env=env).stdout)
                self.assertEqual(stop_exec.get("decision"), expected, exec_num)

            # Additional documented terminal reasons exit cleanly and clear pending local stop state
            with transcript.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "step_index": 13, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-11-29T17:03:00Z",
                }) + "\n")
            self.assertEqual(json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                "cwd": str(repo), "conversationId": "c-loop", "transcriptPath": str(transcript),
                "terminationReason": "NO_TOOL_CALL", "continuationActive": False,
            }), env=env).stdout)["decision"], "continue")
            for reason in ("TERMINAL_STEP_TYPE", "TERMINAL_CUSTOM_HOOK", "INJECTED_RESPONSE"):
                res = json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                    "cwd": str(repo), "conversationId": "c-loop", "transcriptPath": str(transcript),
                    "terminationReason": reason, "continuationActive": False,
                }), env=env).stdout)
                self.assertEqual(res, {}, reason)
            # Local state was cleared by terminal reason, so same turn can block once again if restarted
            self.assertEqual(json.loads(run([agy_hook, "stop"], repo, stdin=json.dumps({
                "cwd": str(repo), "conversationId": "c-loop", "transcriptPath": str(transcript),
                "terminationReason": "NO_TOOL_CALL", "continuationActive": False,
            }), env=env).stdout)["decision"], "continue")

    def test_global_upgrade_replaces_modified_antigravity_hooks_and_reports_up_to_date(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "USERPROFILE": home}
            self.assertEqual(run([INST, "global"], home, env=env).returncode, 0)
            up_clean = run([INST, "global", "--upgrade"], home, env=env)
            self.assertEqual(up_clean.returncode, 0)
            plugin = Path(home) / ".gemini/config/plugins/ai-quality-pack"
            self.assertIn(f"ok (up to date): {plugin / 'hooks/gate_on_stop.py'}", up_clean.stdout)
            self.assertNotIn(f"skip (exists): {plugin / 'hooks/gate_on_stop.py'}", up_clean.stdout)

            (plugin / "hooks/gate_on_stop.py").write_text("# old gate\n", encoding="utf-8")
            (plugin / "hooks/aqp_agy_hook.py").write_text("# old adapter\n", encoding="utf-8")
            up_dirty = run([INST, "global", "--upgrade"], home, env=env)
            self.assertEqual(up_dirty.returncode, 0)
            self.assertEqual(
                (plugin / "hooks/gate_on_stop.py").read_bytes(),
                (PACK / "templates/.claude/hooks/gate_on_stop.py").read_bytes(),
            )
            self.assertEqual(
                (plugin / "hooks/aqp_agy_hook.py").read_bytes(),
                (PACK / "templates/antigravity/hooks/aqp_agy_hook.py").read_bytes(),
            )
            backups = list((plugin / "hooks/.backup").glob("*/gate_on_stop.py"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "# old gate\n")


if __name__ == "__main__":
    unittest.main()
