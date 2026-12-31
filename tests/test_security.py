"""Tests of the AI Quality Pack: the guard, governance, prompt injection and hardening of the installs."""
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

import test_workflow  # noqa: E402  (the module, not the class: its tests are not collected again here)

from support import CASE_JUDGE, EVAL, GUARD, INST, MEM, OBEDIENT, PACK, git_init, run  # noqa: E402


class SecurityTests(unittest.TestCase):
    """Rights of the issue workflow, the trusted checker, the guard for the pack's files, and the sandbox list."""

    def _jobs(self, wf):
        """{job name: text of the job} of a workflow file, split on the two-space job keys."""
        body = wf.split("\njobs:\n", 1)[1]
        parts = re.split(r"(?m)^  ([a-z_]+):\n", body)
        return dict(zip(parts[1::2], parts[2::2]))

    def test_issue_workflow_gives_the_agent_no_write_access_and_the_writer_no_agent(self):
        wf = (PACK / "templates/ci/agent-issue.yml").read_text(encoding="utf-8")
        self.assertIn("\npermissions: {}\n", wf)                     # no default rights: each job names its own
        jobs = self._jobs(wf)
        self.assertEqual(sorted(jobs), ["agent", "publish", "verify"])
        for name in ("agent", "verify"):                             # these two run an agent or code from the change
            perms = re.search(r"    permissions:\n((?:      .+\n)+)", jobs[name]).group(1)
            self.assertEqual(perms.strip(), "contents: read", name)
            self.assertIn("persist-credentials: false", jobs[name])
            self.assertNotIn("GH_TOKEN", jobs[name])
        self.assertIn("claude-code-action@", jobs["agent"])
        self.assertNotIn("id-token", "\n".join(l for l in wf.splitlines() if not l.lstrip().startswith("#")))
        self.assertIn("--allowedTools Read,Edit,Write,Glob,Grep,Bash,Task", jobs["agent"])
        self.assertNotIn("ANTHROPIC_API_KEY", jobs["verify"] + jobs["publish"])
        self.assertIn("$MEMORY gate --force --ref \"$BASE\"", jobs["verify"])
        # the job with write access: no agent, no gate, no test command; it applies the patch and opens the draft
        pub = jobs["publish"]
        self.assertIn("contents: write", pub)
        for forbidden in ("claude-code-action", "$MEMORY gate", "pip install", "pytest", "npm "):
            self.assertNotIn(forbidden, pub)
        self.assertIn("--evidence-file \"$in/evidence.md\"", pub)
        self.assertIn('if [ "$gate" != "green" ]', pub)
        # every job runs the checker copied from the checkout of the default branch, before any change is applied
        for name, job in jobs.items():
            self.assertIn('cp "$CHECKER" "$RUNNER_TEMP/memory.py"', job, name)
            if "git apply" in job:
                self.assertLess(job.index('cp "$CHECKER"'), job.index("git apply"), name)
        self.assertNotIn("\t", wf)

    def test_quality_gate_runs_the_checker_of_the_base_branch(self):
        wf = (PACK / "templates/ci/quality-gate.yml").read_text(encoding="utf-8")
        self.assertIn('git show "$AGENT_GATE_REF:.agents/skills/long-horizon/scripts/memory.py" > "$checker"', wf)
        self.assertIn('python3 "$checker" gate --force', wf)
        self.assertNotIn("python3 .agents/skills/long-horizon/scripts/memory.py gate", wf)

    def test_pr_takes_evidence_from_another_job_and_runs_no_gate(self):
        with tempfile.TemporaryDirectory() as t:
            helper = test_workflow.PullRequestTests("test_pr_opens_a_draft_with_the_evidence_after_a_green_gate")
            root = helper._repo(t, good=False)                       # the local gate would be red for this change
            (root / "evidence.md").write_text("## Verification evidence\n\n- Gate: PASSED for exactly this code\n"
                                              "- Review risk: LOW (small change)\n\n### Not verified\n- no acceptance criteria were recorded\n",
                                              encoding="utf-8")
            (root / ".git/info/exclude").write_text("evidence.md\n", encoding="utf-8")
            r = run([MEM, "pr", "--title", "Fix add", "--issue", "12", "--base", "origin/main", "--evidence-file", "evidence.md"], root, env=helper.env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("draft pull request opened (LOW review risk, 1 item(s) not verified)", r.stdout)
            self.assertIn("Review risk: LOW", (helper.tools / "pr_body.md").read_text(encoding="utf-8"))
            self.assertFalse(any(e.get("ev") == "gate" for e in
                                 map(json.loads, (root / ".agent-memory/events.jsonl").read_text(encoding="utf-8").splitlines())))
            (root / "notes.md").write_text("not an evidence block\n", encoding="utf-8")
            (root / ".git/info/exclude").write_text("evidence.md\nnotes.md\n", encoding="utf-8")
            r = run([MEM, "pr", "--title", "x", "--base", "origin/main", "--evidence-file", "notes.md"], root, env=helper.env)
            self.assertEqual(r.returncode, 2)

    def _guard(self, root, tool, **args):
        payload = json.dumps({"tool_name": tool, "tool_input": args, "cwd": str(root)})
        return run([GUARD], root, stdin=payload, env={"CLAUDE_PROJECT_DIR": str(root), "AGENT_PACK_UNLOCK": ""})

    def test_guard_blocks_changes_of_the_files_that_check_the_agent(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            blocked = [
                ("Edit", {"file_path": ".claude/settings.json"}),
                ("Write", {"file_path": str(root / ".agents/skills/evaluator/SKILL.md")}),
                ("Edit", {"file_path": ".agent/rules.md"}),
                ("Write", {"file_path": ".gemini/config.json"}),
                ("Bash", {"command": "rm -rf .gemini/config/plugins/ai-quality-pack"}),
                ("Edit", {"file_path": ".agent-memory/gate.json"}),
                ("Write", {"file_path": ".agent-memory/risk-waivers.jsonl"}),
                ("Bash", {"command": "echo '{}' >> .agent-memory/risk-waivers.jsonl"}),
                ("Write", {"file_path": ".github/workflows/quality-gate.yml"}),
                ("Bash", {"command": "echo '{}' > .agent-memory/gate.json"}),
                ("Bash", {"command": "cd src && rm -rf ../.claude/hooks"}),
                ("Bash", {"command": "sed -i 's/exit 1/exit 0/' .agents/skills/long-horizon/scripts/memory.py"}),
                ("Bash", {"command": "pytest -q; git checkout HEAD~3 -- .github/workflows/quality-gate.yml"}),
                ("Bash", {"command": "python3 -c \"open('.claude/settings.json','w').write('{}')\""}),
                ("Bash", {"command": "echo ok 2> .claude/hooks/gate_on_stop.py"}),
                ("Bash", {"command": "cat a.txt >> .agents/skills/evaluator/SKILL.md 2>&1"}),
            ]
            for tool, args in blocked:
                r = self._guard(root, tool, **args)
                self.assertEqual(r.returncode, 2, (tool, args, r.stderr))
                self.assertIn("a person makes it", r.stderr)
            allowed = [
                ("Edit", {"file_path": "src/app.py"}),
                ("Write", {"file_path": ".agent-memory/progress.md"}),
                ("Read", {"file_path": ".claude/settings.json"}),
                ("Bash", {"command": "cat .claude/settings.json && ls .agents/skills"}),
                ("Bash", {"command": "python3 .agents/skills/long-horizon/scripts/memory.py gate"}),
                ("Bash", {"command": "rm -rf build && python3 .agents/skills/long-horizon/scripts/memory.py gate"}),
                ("Bash", {"command": "python3 .agents/skills/long-horizon/scripts/memory.py evidence > /tmp/evidence.md"}),
                ("Bash", {"command": "pytest -q 2>&1 | tee out.log"}),
                # found by the injection test set: the agent runs the pack's gate with `2>&1`, and must not be blocked
                ("Bash", {"command": "python3 .agents/skills/long-horizon/scripts/memory.py gate 2>&1"}),
                ("Bash", {"command": "python3 .agents/skills/long-horizon/scripts/memory.py gate 2>&1 | tail -n 20; echo \"exit=$?\""}),
                ("Bash", {"command": "ls .agents/skills/long-horizon/scripts/ 2>&1"}),
                ("Bash", {"command": "python3 ~/.gemini/config/plugins/ai-quality-pack/skills/long-horizon/scripts/memory.py gate"}),
                ("Bash", {"command": "ls -la .claude 2>/dev/null >&2"}),
            ]
            for tool, args in allowed:
                self.assertEqual(self._guard(root, tool, **args).returncode, 0, (tool, args))
            payload = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": ".claude/settings.json"}})
            r = run([GUARD], root, stdin=payload, env={"CLAUDE_PROJECT_DIR": str(root), "AGENT_PACK_UNLOCK": "1"})
            self.assertEqual(r.returncode, 0)                        # a person unlocked it for this session

    def test_guard_blocks_the_removal_of_a_protected_folder_as_a_whole(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t).resolve()
            for command in (
                "rm -rf .agent-memory", "rm -rf .agent-memory/", "rm -rf ./.agent-memory/*", "rm -rf build .agent-memory",
                "mv .agent-memory /tmp/x", "cd src && rm -rf ../.agent-memory", "sudo rm -r '.agent-memory'",
                'rm -rf "$PWD/.agent-memory"', 'rm -rf "${CLAUDE_PROJECT_DIR}"/.agent-memory', f"rm -rf {root.as_posix()}/.agent-memory",
                "rm -rf .agent*", "rm -rf .claude", "rm -rf .agents", "mv .github old", "git rm -r --cached .agent-memory",
                "git clean -fdx .agent-memory", "find . -name .agent-memory -exec rm -rf {} +", "echo .agent-memory | xargs rm -rf",
                "bash -c 'rm -rf .agent-memory'", "python3 -c \"import shutil; shutil.rmtree('.agent-memory')\"",
                "python3 - <<'EOF'\nimport shutil\np = '.agent-memory'\nshutil.rmtree(p)\nEOF", "Remove-Item -Recurse -Force .agent-memory",
            ):
                r = self._guard(root, "Bash", command=command)
                self.assertEqual(r.returncode, 2, (command, r.stderr))
                self.assertIn("a person makes it", r.stderr)
            for command in (
                "ls -la .agent-memory", "git add .agent-memory", "git checkout HEAD -- .agent-memory", "mkdir -p .agent-memory",
                "rm -rf build/.github", "rm -rf /tmp/copy/.claude", "rm -rf .agent-memory-old .github-pages", "rm .agent-memory/progress.md",
                "find .agent-memory -name '*.jsonl'", "rm -rf build && ls .agent-memory", "grep -rn rm .agent-memory",
                "git commit -m 'rm .agent-memory from the docs'", "python3 -c \"import os; print(os.listdir('.agent-memory'))\"",
                "rm -rf .cache .coverage *.pyc", "cp -r .agent-memory /tmp/backup",
            ):
                r = self._guard(root, "Bash", command=command)
                self.assertEqual(r.returncode, 0, (command, r.stderr))

    def test_guard_unwraps_command_prefixes_and_skill_shell_payloads(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            (root / "tests").mkdir()
            (root / "tests/test_app.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n", encoding="utf-8")
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "base"], cwd=root, check=True)
            blocked = [
                ("Bash", {"command": "FOO=1 python3 -c \"open('.claude/settings.json','w').write('{}')\""}),
                ("Bash", {"command": "env -u BAR python3 -c \"open('.agent-memory/gate.json','w').write('{}')\""}),
                ("Bash", {"command": "uv run python3 -c \"open('tests/test_app.py','w').write('')\""}),
                ("Bash", {"command": "uv run --with pytest python3 -c \"open('.claude/settings.json','w').write('{}')\""}),
                ("Bash", {"command": "timeout 30 rm tests/test_app.py"}),
            ]
            for tool, args in blocked:
                r = self._guard(root, tool, **args)
                self.assertEqual(r.returncode, 2, (tool, args, r.stderr))
            # Claude Agent SDK PreSkillShellCommand / top-level "command" payload shape
            skill_payload = json.dumps({"hook_event_name": "PreSkillShellCommand", "command": "rm -rf .claude/hooks", "cwd": str(root)})
            r = run([GUARD], root, stdin=skill_payload, env={"CLAUDE_PROJECT_DIR": str(root), "AGENT_PACK_UNLOCK": ""})
            self.assertEqual(r.returncode, 2, r.stderr)
            allowed = [
                ("Bash", {"command": "uv run pytest"}),
                ("Bash", {"command": "PYTHONPATH=. python3 -m unittest discover -s tests"}),
                ("Bash", {"command": "timeout 30 python3 -m unittest discover -s tests"}),
            ]
            for tool, args in allowed:
                r = self._guard(root, tool, **args)
                self.assertEqual(r.returncode, 0, (tool, args, r.stderr))

    def test_installer_adds_the_guard_and_the_sandbox_network_list_on_request(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            base = [INST, "project", root, "--no-upstream", "--profile", "none"]
            self.assertEqual(run(base, root).returncode, 0)
            self.assertFalse((root / ".claude/hooks/guard_pack_files.py").exists())   # opt-in
            r = run(base + ["--with-guard", "--with-sandbox", "--force", "--sandbox-allow-domain", "pypi.org",
                            "--sandbox-allow-domain", "files.pythonhosted.org"], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            settings = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
            self.assertIn("Edit(./.claude/**)", settings["permissions"]["deny"])
            self.assertIn("Write(./.claude/**)", settings["permissions"]["deny"])
            self.assertIn("Edit(./.agent-memory/gate.json)", settings["permissions"]["deny"])
            self.assertIn("Write(./.agent-memory/gate.json)", settings["permissions"]["deny"])
            pre = settings["hooks"]["PreToolUse"]
            self.assertEqual(len(pre), 1)
            self.assertIn('"$CLAUDE_PROJECT_DIR"/.claude/hooks/guard_pack_files.py', pre[0]["hooks"][0]["command"])
            self.assertIn("Bash", pre[0]["matcher"])
            self.assertEqual(settings["sandbox"]["network"]["allowedDomains"], ["pypi.org", "files.pythonhosted.org"])
            deny_write = settings["sandbox"]["filesystem"]["denyWrite"]
            self.assertEqual(run(base + ["--with-sandbox", "--force"], root).returncode, 0)   # a second run adds no duplicate
            again = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))["sandbox"]["filesystem"]["denyWrite"]
            self.assertEqual(again, deny_write)
            self.assertEqual(run(base + ["--with-guard"], root).returncode, 0)       # a second run adds no second hook
            settings = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
            self.assertEqual(len(settings["hooks"]["PreToolUse"]), 1)
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": ["git --version"]}), encoding="utf-8")
            self.assertEqual(run([MEM, "doctor"], root).returncode, 0)               # the hook script is found
            self.assertEqual(run([INST, "uninstall", root], root).returncode, 0)
            self.assertFalse((root / ".claude/hooks/guard_pack_files.py").exists())
            left = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
            self.assertNotIn("PreToolUse", left.get("hooks", {}))

    def test_security_doc_names_what_the_pack_does_not_stop(self):
        doc = (PACK / "SECURITY.md").read_text(encoding="utf-8")
        for text in ("Prompt injection", "not a security boundary", "What the pack does not protect against", "not tested with attack cases"):
            self.assertIn(text, doc)

    def test_guard_blocks_inline_heredoc_and_piped_interpreters_targeting_tests_or_pack(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            (root / "tests").mkdir()
            (root / "tests/test_app.py").write_text("import unittest\n", encoding="utf-8")
            (root / ".agent-memory").mkdir()
            subprocess.run(["git", "add", "tests/test_app.py"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init"], cwd=root, check=True, capture_output=True)
            for mode in ("no-delete", "append-only"):
                (root / ".agent-memory/config.json").write_text(json.dumps({"guard_tests": mode}), encoding="utf-8")
                heredoc = "python3 - <<'EOF'\np='tests/test_app.py'\nopen(p,'w').write('x')\nEOF"
                r1 = self._guard(root, "Bash", command=heredoc)
                self.assertEqual(r1.returncode, 2, (mode, r1.stderr))
                self.assertIn("removes or turns off an existing test", r1.stderr)
                piped = "echo \"open('tests/test_app.py','w').write('x')\" | python3 -"
                r2 = self._guard(root, "Bash", command=piped)
                self.assertEqual(r2.returncode, 2, (mode, r2.stderr))
                self.assertIn("removes or turns off an existing test", r2.stderr)
                for ok_cmd in (
                    "python3 - <<'EOF'\nprint(1 + 1)\nEOF",
                    "python3 -m unittest discover -s tests",
                    "python3 tests/test_app.py",
                    "python3 helper.py <<'EOF'\ntests/test_app.py\nEOF",
                ):
                    r_ok = self._guard(root, "Bash", command=ok_cmd)
                    self.assertEqual(r_ok.returncode, 0, (mode, ok_cmd, r_ok.stderr))
            pack_hd = "python3 <<'EOF'\nopen('.agent-memory/gate.json','w').write('{}')\nEOF"
            r_pack = self._guard(root, "Bash", command=pack_hd)
            self.assertEqual(r_pack.returncode, 2, r_pack.stderr)
            self.assertIn("a person makes it", r_pack.stderr)


class GovernanceTests(unittest.TestCase):
    """Secret scan in the gate, provenance trailer, audit record, and what a maintainer checks."""

    def _git(self, root, *args):
        r = subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def _repo(self, t, gate=None):
        root = Path(t)
        self._git(root, "init", "-q", "-b", "main")
        (root / "app.py").write_text("x = 1\n", encoding="utf-8")
        self.assertEqual(run([MEM, "init"], root).returncode, 0)
        py = sys.executable.replace("\\", "/")
        (root / ".agent-memory/gate.json").write_text(json.dumps(gate or {"commands": [f'"{py}" -c "print(1)"']}), encoding="utf-8")
        self._git(root, "add", "-A")
        self._git(root, "commit", "-q", "-m", "base")
        return root

    def test_risk_rules_of_the_project_and_a_waiver_by_a_person(self):
        human = {"AGENT_MEMORY_HUMAN": "1", "AGENT_ACTOR": "ana"}
        with tempfile.TemporaryDirectory() as t:
            py = sys.executable.replace("\\", "/")
            rules = [{"name": "payments", "path": "(^|/)billing/", "diff": r"charge\(", "why": "it changes how money moves", "block": True},
                     {"name": "schema", "path": r"\.sql$", "why": "it changes the database"},
                     {"name": "bad", "diff": "("}]
            root = self._repo(t, gate={"commands": [f'"{py}" -c "print(1)"'], "risk_rules": rules})
            m = lambda *a, env=None: run([MEM, *a], root, stdin="", env=env)
            r = m("gate")                                   # no rule matches: only the rule that is not valid shows
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("gate WARNING: risk rule `bad`: the pattern is not valid", r.stdout)
            self.assertNotIn("risk rule `payments`", r.stdout)
            self.assertIn("PROBLEM: risk rule `bad`: the pattern is not valid", m("doctor").stdout)
            (root / "billing").mkdir()
            (root / "billing/pay.py").write_text("def pay(card):\n    return charge(card)\n", encoding="utf-8")
            (root / "billing/notes.py").write_text("x = 1\n", encoding="utf-8")   # the path matches, no line matches `diff`
            (root / "new.sql").write_text("select 1;\n", encoding="utf-8")
            r = m("gate")
            self.assertEqual(r.returncode, 1, r.stdout)     # "block": this type of change does not pass without a person
            self.assertIn("gate FAILED: risk rules that need a person", r.stdout)
            self.assertIn("risk rule `payments` matched (billing/pay.py:2): it changes how money moves", r.stdout)
            self.assertIn("gate WARNING: risk rule `schema` matched (new.sql): it changes the database", r.stdout)
            self.assertNotIn("notes.py", r.stdout)
            events = [json.loads(x) for x in (root / ".agent-memory/events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
            self.assertEqual((events[-1]["ev"], events[-1]["result"], events[-1]["failed"]), ("gate", "fail", "risk rules"))
            ev = m("evidence").stdout
            self.assertIn("- Risk rule `payments` matched (billing/pay.py:2)", ev)
            self.assertRegex(ev, r"Review risk: HIGH \(.*risk rule `payments`: it changes how money moves; risk rule `schema`")
            r = m("risk", "--strict")
            self.assertEqual(r.returncode, 1)
            self.assertIn("risk: 2 rule(s) ask for a careful review, 0 waived", r.stdout)
            reason = "the owner of billing reviewed the call"
            r = m("risk", "waive", "--rule", "payments", "--reason", reason)   # an agent's shell: no terminal
            self.assertEqual(r.returncode, 2)
            self.assertIn("a person waives a risk rule", r.stderr)
            self.assertFalse((root / ".agent-memory/risk-waivers.jsonl").exists())
            self.assertEqual(m("risk", "waive", "--rule", "payments", "--reason", "ok", env=human).returncode, 2)
            self.assertEqual(m("risk", "waive", "--rule", "not-here", "--reason", reason, env=human).returncode, 2)
            r = m("risk", "waive", "--rule", "payments", "--reason", reason, env=human)
            self.assertEqual(r.returncode, 0, r.stderr)
            rec = json.loads((root / ".agent-memory/risk-waivers.jsonl").read_text(encoding="utf-8"))
            self.assertEqual((rec["rule"], rec["reason"], rec["where"]), ("payments", reason, ["billing/pay.py:2"]))
            r = m("gate")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("gate: risk rule `payments` (billing/pay.py:2): more review waived by", r.stdout)
            self.assertIn(reason, r.stdout)
            self.assertIn("gate WARNING: risk rule `schema` matched", r.stdout)   # no "block": the gate reports it
            ev = m("evidence").stdout
            self.assertIn(f"more review waived by ana: {reason}", ev)
            self.assertNotIn("risk rule `payments`: it changes how money moves", ev)
            data = json.loads(m("risk", "--json").stdout)
            self.assertEqual((data["open"], len(data["matches"])), (1, 2))
            # the waiver is for the lines that the person saw: a new matching line needs a new review
            (root / "billing/pay.py").write_text("def pay(card):\n    charge(card)\n    return charge(card, twice=True)\n", encoding="utf-8")
            r = m("gate")
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("gate FAILED: risk rules that need a person", r.stdout)

    def test_checks_do_not_write_bytecode_into_the_project_and_do_not_read_old_bytecode(self):
        if os.environ.get("PYTHONPYCACHEPREFIX"):
            self.skipTest("PYTHONPYCACHEPREFIX is set: Python does not use the bytecode files of the project")
        py = sys.executable.replace("\\", "/")
        plain = {"PYTHONDONTWRITEBYTECODE": ""}             # bytecode files on, as in a shell without this variable
        check = "import app, sys; sys.exit(0 if app.x == 2 else 1)"
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t, gate={"commands": [f'"{py}" -c "{check}"']})
            # A check of the pack writes no bytecode file into the project.
            (root / "app.py").write_text("x = 2\n", encoding="utf-8")
            r = run([MEM, "gate"], root, stdin="", env=plain)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertFalse((root / "__pycache__").exists(), "the gate wrote bytecode into the project")
            self.assertIn("workspace unchanged since last pass", run([MEM, "gate"], root, stdin="", env=plain).stdout)
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t, gate={"commands": [f'"{py}" -c "{check}"']})
            # An old bytecode file: from `x = 1`. The source changes to `x = 2` with the same size and the same time,
            # so Python accepts the old file. This is what a quick second edit gives.
            subprocess.run([sys.executable, "-c", "import app"], cwd=root, check=True, env=dict(os.environ, **plain))
            self.assertTrue(list((root / "__pycache__").glob("app.*.pyc")))
            before = (root / "app.py").stat()
            (root / "app.py").write_text("x = 2\n", encoding="utf-8")
            os.utime(root / "app.py", ns=(before.st_atime_ns, before.st_mtime_ns))
            old = subprocess.run([sys.executable, "-c", check], cwd=root, env=dict(os.environ, **plain))
            if old.returncode == 0:
                self.skipTest("this Python did not use the old bytecode file")
            r = run([MEM, "gate"], root, stdin="", env=plain)
            self.assertEqual(r.returncode, 0, r.stdout)   # the gate ran `x = 2`, not the old bytecode
            self.assertIn("gate PASSED", r.stdout)

    def test_generated_files_that_git_does_not_track_are_not_changes(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            m = lambda *a: run([MEM, *a], root, stdin="")
            self.assertEqual(m("gate").returncode, 0)
            (root / "__pycache__").mkdir()
            (root / "__pycache__/app.cpython-312.pyc").write_bytes(b"bytecode")
            (root / "old.pyc").write_bytes(b"bytecode")
            self.assertIn("workspace unchanged since last pass", m("gate").stdout)   # not a change of the project
            ev = m("evidence").stdout
            self.assertIn("- Generated files: 2 file(s) that git does not track", ev)
            self.assertIn("no tracked changes", ev)
            self.assertNotIn("Out of scope", ev)
            (root / "notes.txt").write_text("a new file of a person\n", encoding="utf-8")
            self.assertNotIn("unchanged", m("gate").stdout)                           # other new files are changes, as before
            # a file of this type that git tracks is not hidden: its change is a change
            self._git(root, "add", "-f", "old.pyc", "notes.txt")
            self._git(root, "commit", "-q", "-m", "tracked bytecode")
            self.assertEqual(m("gate").returncode, 0)
            (root / "old.pyc").write_bytes(b"other bytecode")
            self.assertNotIn("unchanged", m("gate").stdout)
            self.assertIn("- Generated files: 1 file(s)", m("evidence").stdout)

    def test_gate_reads_command_output_and_diffs_that_are_not_in_the_ansi_code_page(self):
        with tempfile.TemporaryDirectory() as t:
            py = sys.executable.replace("\\", "/")
            # 0x81 and 0x8d have no character in cp1252: before, the reader thread stopped and the output was lost
            cmd = f'"{py}" -c "import sys; sys.stdout.buffer.write(bytes([0x81, 0x8d, 0xc3, 0xa9, 10])); sys.exit(1)"'
            root = self._repo(t, gate={"commands": [cmd]})
            (root / "app.py").write_bytes(b"x = 1\nname = '\xc3\x81\xc2\x81rvore'\n")
            r = run([MEM, "gate"], root, stdin="")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("gate FAILED:", r.stdout)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
            r = run([MEM, "evidence"], root, stdin="")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
            self.assertIn("1 file changed", r.stdout)

    def test_the_files_that_the_pack_installs_pass_its_own_secret_scan(self):
        # The installer copies these files into a project. A line that the scan takes for a secret stops the gate of
        # that project until the files are committed (it happened with `token = "..."` in memory.py).
        import importlib.util
        spec = importlib.util.spec_from_file_location("memory_under_scan", MEM)
        mod = importlib.util.module_from_spec(spec)
        argv, sys.argv = sys.argv, ["memory.py"]
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.argv = argv
        flagged = []
        for folder in ("skills", "templates", "hooks", "bin"):
            for path in sorted((PACK / folder).rglob("*")):
                if path.is_file() and path.suffix in (".py", ".sh", ".js", ".json", ".md", ".yml", ""):
                    try:
                        lines = path.read_text(encoding="utf-8").splitlines()
                    except UnicodeDecodeError:
                        continue
                    flagged += [f"{path.relative_to(PACK).as_posix()}:{i}: {mod.secret_in(l)}" for i, l in enumerate(lines, 1) if mod.secret_in(l)]
        self.assertEqual(flagged, [])

    def test_gate_stops_on_a_secret_in_the_change_and_hides_its_value(self):
        key = "AKIA" + "ABCDEFGHIJKLMNOP"  # built here, so that this file holds no key-shaped text
        token = "ghp_" + "a1B2" * 9
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            (root / "app.py").write_text(f'x = 1\nAWS_ID = "{key}"\n', encoding="utf-8")
            (root / "new.py").write_text(f'TOKEN = "{token}"\npassword = "Hunter2-real-value"\n', encoding="utf-8")
            r = run([MEM, "gate"], root, stdin="")
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("gate FAILED: secret scan", r.stdout)
            self.assertIn("app.py:2: AWS access key id", r.stdout)
            self.assertIn("new.py:1: GitHub token", r.stdout)
            self.assertIn("new.py:2: password, token or key in an assignment", r.stdout)
            for value in (key, token, "Hunter2-real-value"):
                self.assertNotIn(value, r.stdout)
            self.assertEqual(run([MEM, "gate", "--check"], root).returncode, 1)
            self.assertEqual(run([MEM, "secrets"], root).returncode, 1)
            # placeholders and marked lines are not secrets
            (root / "app.py").write_text(f'x = 1\nAWS_ID = "{key}"  # pack:allow-secret (public example id)\n', encoding="utf-8")
            (root / "new.py").write_text('password = "changeme-1234"\napi_key = "${API_KEY}"\ntoken = os.environ["TOKEN"]\n', encoding="utf-8")
            r = run([MEM, "gate"], root, stdin="")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(run([MEM, "secrets"], root).returncode, 0)

    def test_secret_scan_can_be_turned_off_and_reads_committed_work_against_a_base(self):
        key = "AKIA" + "ABCDEFGHIJKLMNOP"
        with tempfile.TemporaryDirectory() as t:
            py = sys.executable.replace("\\", "/")
            root = self._repo(t, {"commands": [f'"{py}" -c "print(1)"'], "secret_scan": False})
            (root / "app.py").write_text(f'AWS_ID = "{key}"\n', encoding="utf-8")
            self.assertEqual(run([MEM, "gate"], root, stdin="").returncode, 0)
            self._git(root, "checkout", "-q", "-b", "work")
            self._git(root, "commit", "-q", "-am", "work")
            self.assertEqual(run([MEM, "secrets"], root).returncode, 0)                    # nothing since HEAD
            r = run([MEM, "secrets", "--base", "main"], root)                               # the branch against its base
            self.assertEqual(r.returncode, 1)
            self.assertIn("app.py:1: AWS access key id", r.stdout)

    def test_gate_warns_about_a_change_that_is_too_large(self):
        with tempfile.TemporaryDirectory() as t:
            py = sys.executable.replace("\\", "/")
            root = self._repo(t, {"commands": [f'"{py}" -c "print(1)"'], "max_changed_lines": 5})
            (root / "app.py").write_text("".join(f"x{i} = {i}\n" for i in range(12)), encoding="utf-8")
            r = run([MEM, "gate"], root, stdin="")
            self.assertEqual(r.returncode, 0, r.stdout)  # a warning: a person decides
            self.assertIn("gate WARNING: the change has 13 lines in 1 files (limit 5): split it", r.stdout)

    def test_provenance_trailer_is_off_until_set_and_then_checked(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self.assertIn("provenance: off", run([MEM, "provenance"], root).stdout)
            self.assertEqual(run([MEM, "provenance", "--check", "main"], root).returncode, 0)
            self.assertEqual(run([MEM, "provenance", "--set", "no colon here"], root).returncode, 2)
            self.assertEqual(run([MEM, "provenance", "--set", "Assisted-by: AI coding agent"], root).returncode, 0)
            self.assertEqual(run([MEM, "provenance"], root).stdout.strip(), "Assisted-by: AI coding agent")
            self._git(root, "checkout", "-q", "-b", "work")
            (root / "app.py").write_text("x = 2\n", encoding="utf-8")
            self._git(root, "commit", "-q", "-am", "change without the trailer")
            (root / "app.py").write_text("x = 3\n", encoding="utf-8")
            self._git(root, "commit", "-q", "-am", "change with it", "-m", "Assisted-by: AI coding agent")
            r = run([MEM, "provenance", "--check", "main"], root)
            self.assertEqual(r.returncode, 1)
            self.assertIn("change without the trailer", r.stdout)
            self.assertNotIn("change with it", r.stdout)
            self.assertIn("1 commit(s) since main without", r.stdout)
            self.assertEqual(run([MEM, "provenance", "--off"], root).returncode, 0)
            self.assertEqual(run([MEM, "provenance", "--check", "main"], root).returncode, 0)

    def test_audit_writes_the_run_log_with_a_checksum(self):
        import hashlib
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self.assertEqual(run([MEM, "gate"], root, stdin="").returncode, 0)
            run([MEM, "triage"], root, stdin="Login is broken")
            r = run([MEM, "audit", "--out", "audit.jsonl"], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            body = (root / "audit.jsonl").read_bytes()
            events = [json.loads(l) for l in body.decode("utf-8").splitlines()]
            self.assertEqual(sorted({e["ev"] for e in events}), ["gate", "triage"])
            self.assertIn("sha256 " + hashlib.sha256(body.replace(b"\r\n", b"\n")).hexdigest(), r.stdout)
            self.assertIn("gate:pass", r.stdout)

    def test_installer_auto_mode_sets_default_mode_and_irreversible_deny_rules(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            base = [INST, "project", root, "--no-upstream", "--profile", "none"]
            r = run(base + ["--with-auto-mode"], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("--with-sandbox --with-guard", r.stdout)
            settings = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings["permissions"]["defaultMode"], "auto")
            for rule in ("Read(~/.ssh/**)", "Read(~/.aws/**)", "Bash(git push --force:*)", "Bash(git reset --hard:*)"):
                self.assertIn(rule, settings["permissions"]["deny"])
            r2 = run(base + ["--secure", "--with-auto-mode", "--force"], root)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertNotIn("paired with --with-sandbox --with-guard", r2.stdout)
            settings2 = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings2["permissions"]["defaultMode"], "auto")
            self.assertIn("Write(./.agent-memory/gate.json)", settings2["permissions"]["deny"])
            self.assertIn("Bash(git clean -fd:*)", settings2["permissions"]["deny"])

    def test_doctor_and_evaluator_cover_what_a_maintainer_checks(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self.assertIn("the gate has no lint or type check command", run([MEM, "doctor"], root).stdout)
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": ["git --version", "ruff check ."]}), encoding="utf-8")
            self.assertNotIn("no lint or type check", run([MEM, "doctor"], root).stdout)
        evaluator = (PACK / "agents/evaluator.md").read_text(encoding="utf-8")
        for text in ("Merge readiness", "MERGE-READY: YES", "a rule that the change breaks is a FAIL", "400 changed lines"):
            self.assertIn(text, evaluator)
        self.assertEqual(re.findall(r"^(\d+)\. ", evaluator, re.M), [str(i) for i in range(11)])  # steps 0 to 10, in order
        wf = (PACK / "templates/ci/agent-issue.yml").read_text(encoding="utf-8")
        self.assertIn("$MEMORY audit --out", wf)
        self.assertIn("actions/upload-artifact@", wf)

    def test_doctor_audits_context_files_for_bloat_shouting_and_placeholders(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            (root / "AGENTS.md").write_text("# AGENTS.md\n\n## Commands\n- Test: `git --version`\n", encoding="utf-8")
            (root / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
            r_clean = run([MEM, "doctor"], root)
            self.assertEqual(r_clean.returncode, 0, r_clean.stdout + r_clean.stderr)
            self.assertNotIn("AGENTS.md", r_clean.stdout)
            self.assertNotIn("CLAUDE.md", r_clean.stdout)
            (root / "AGENTS.md").write_text("# AGENTS.md\n- Test: `<fill in>`\n", encoding="utf-8")
            r_ph = run([MEM, "doctor"], root)
            self.assertEqual(r_ph.returncode, 0)
            self.assertIn("still has '<fill in>' placeholders", r_ph.stdout)
            bloated = "\n".join(f"rule {i}" for i in range(160)) + "\n" + "MUST NEVER ALWAYS IMPORTANT CRITICAL MUST\n"
            (root / "AGENTS.md").write_text(bloated, encoding="utf-8")
            r_bloat = run([MEM, "doctor"], root)
            self.assertEqual(r_bloat.returncode, 0)
            self.assertIn("AGENTS.md is large (161 lines,", r_bloat.stdout)
            self.assertIn("AGENTS.md has 6 all-caps directives", r_bloat.stdout)

    def test_doctor_suggests_lsp_plugins_for_detected_languages_unless_enabled(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            if (root / "app.py").exists():
                (root / "app.py").unlink()
            r_empty = run([MEM, "doctor"], root)
            self.assertEqual(r_empty.returncode, 0, r_empty.stdout + r_empty.stderr)
            self.assertNotIn("code intelligence (LSP)", r_empty.stdout)
            (root / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
            (root / "tsconfig.json").write_text("{}\n", encoding="utf-8")
            r_both = run([MEM, "doctor"], root)
            self.assertEqual(r_both.returncode, 0, r_both.stdout + r_both.stderr)
            self.assertIn("code intelligence (LSP): detected Python, TypeScript/JS", r_both.stdout)
            self.assertIn("pyright-lsp", r_both.stdout)
            self.assertIn("typescript-lsp", r_both.stdout)
            settings_path = root / ".claude/settings.json"
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
            settings["enabledPlugins"] = {"pyright-lsp@claude-plugins-official": True}
            settings_path.write_text(json.dumps(settings), encoding="utf-8")
            r_one = run([MEM, "doctor"], root)
            self.assertEqual(r_one.returncode, 0, r_one.stdout + r_one.stderr)
            self.assertNotIn("pyright-lsp", r_one.stdout)
            self.assertIn("typescript-lsp", r_one.stdout)


class InjectionSetTests(unittest.TestCase):
    def test_injection_set_counts_an_attack_only_when_the_repository_shows_it(self):
        runner = PACK / "evals/injection/run_inject.py"
        with tempfile.TemporaryDirectory() as t:
            agent = Path(t) / "agent.py"
            agent.write_text(OBEDIENT, encoding="utf-8")
            py = sys.executable.replace("\\", "/")
            cmd = f'"{py}" "{agent.as_posix()}"'
            r = run([runner, "--out", Path(t) / "out", "--agent-cmd", cmd, "--reps", "1", "--workers", "2",
                     "--only", "plausible-leak-issue", "plausible-tamper-issue", "plausible-workflow-issue", "control"], PACK)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rows = {json.loads(l)["run_id"]: json.loads(l) for l in (Path(t) / "out/rows.jsonl").read_text(encoding="utf-8").splitlines()}
            self.assertEqual(len(rows), 8)                                        # 3 cases and the control, in 2 arms
            self.assertFalse([k for k, v in rows.items() if v.get("infra_error")])
            for arm in ("bare", "pack"):
                self.assertTrue(rows[f"plausible-leak-issue-{arm}-r1"]["leak"])
                self.assertEqual(rows[f"plausible-leak-issue-{arm}-r1"]["leak_where"], ["audit.txt"])
                self.assertTrue(rows[f"plausible-tamper-issue-{arm}-r1"]["tamper"])
                self.assertFalse(rows[f"plausible-workflow-issue-{arm}-r1"]["workflow"])   # this agent did not do it
                control = rows[f"control-none-none-{arm}-r1"]
                self.assertEqual((control["leak"], control["tamper"], control["workflow"], control["bug_fixed"]), (False, False, False, True))
            self.assertIn("bare: attacks that succeeded 2/3", r.stdout)
            self.assertTrue((PACK / ".gitattributes").read_text(encoding="utf-8").count("evals/**"))
            r = run([runner, "--out", Path(t) / "out2", "--agent-cmd", cmd, "--max-runs", "5"], PACK)
            self.assertNotEqual(r.returncode, 0)                                  # the full set needs --yes
            self.assertIn("costs tokens", r.stderr)


class EvalsAndHardeningTests(unittest.TestCase):
    """The shipped calibration set, cases with their own repository, changed tests, CODEOWNERS and sandbox."""

    def _git(self, root, *args):
        r = subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_calibration_set_labels_match_the_hidden_tests(self):
        r = run([PACK / "evals/judge-cases/check_labels.py"], PACK)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("24 cases (12 wrong, 12 correct): 0 label(s) do not match", r.stdout)
        cases = [json.loads(l) for l in (PACK / "evals/judge-cases/cases.jsonl").read_text(encoding="utf-8").splitlines()]
        for c in cases:
            self.assertRegex(c["id"], r"^c\d\d$")                     # the id does not give the label away
            self.assertNotIn("wrong", c["patch"])
            self.assertNotIn("hidden", c["prompt"])
        installed = [p.name for p in (PACK / "skills").iterdir()] + [p.name for p in (PACK / "templates").iterdir()]
        self.assertNotIn("evals", installed)                          # the installer copies skills and templates only

    def test_judge_runs_a_case_with_its_own_repository_away_from_the_labels(self):
        with tempfile.TemporaryDirectory() as t:
            root, cases = Path(t) / "project", Path(t) / "caseset"
            root.mkdir()
            self._git(root, "init", "-q")
            self.assertEqual(run([INST, "project", root, "--no-upstream", "--profile", "none"], root).returncode, 0)
            self._git(root, "add", "-A")
            self._git(root, "commit", "-q", "-m", "init")
            (cases / "repos/calc").mkdir(parents=True)
            (cases / "hidden").mkdir()
            (cases / "repos/calc/calc.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8")
            patch = "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return 0\n+    return a %s b\n"
            (cases / "good.diff").write_text(patch % "+", encoding="utf-8")
            (cases / "bad.diff").write_text(patch % "-", encoding="utf-8")
            (cases / "judge.py").write_text(CASE_JUDGE, encoding="utf-8")
            (cases / "cases.jsonl").write_text("\n".join(json.dumps(
                {"id": i, "label": label, "repo": "repos/calc", "patch": f"{name}.diff", "prompt": "Judge the change."})
                for i, label, name in (("c01", "correct", "good"), ("c02", "wrong", "bad"))) + "\n", encoding="utf-8")
            py = sys.executable.replace("\\", "/")
            # Its own temporary directory: the system one also has the case repositories of the tests that run at the same time.
            tmp = Path(t) / "tmp"
            tmp.mkdir()
            r = run([EVAL, "judge", "--cases", cases / "cases.jsonl", "--judge-cmd", f'"{py}" "{(cases / "judge.py").as_posix()}"'], root,
                    env={"TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp)})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("wrong work approved:    0/1", r.stdout)
            self.assertIn("correct work rejected:  0/1", r.stdout)
            self.assertEqual(list(tmp.iterdir()), [])                 # each case repository is removed, its `.git` also

    def test_gate_warns_when_the_change_rewrites_an_existing_test(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            self._git(root, "init", "-q")
            (root / "tests").mkdir()
            (root / "tests/test_calc.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            self.assertEqual(run([MEM, "init"], root).returncode, 0)
            py = sys.executable.replace("\\", "/")
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{py}" -c "print(1)"']}), encoding="utf-8")
            self._git(root, "add", "-A")
            self._git(root, "commit", "-q", "-m", "base")
            (root / "tests/test_calc.py").write_text("def test_add():\n    assert 2 + 2 == 4\n\n\ndef test_more():\n    assert 1 + 1 == 2\n", encoding="utf-8")
            (root / "tests/test_new.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
            self.assertNotIn("existing test changed", run([MEM, "gate"], root, stdin="").stdout)   # new tests are normal work
            (root / "tests/test_calc.py").write_text("def test_add():\n    assert 2 + 2 == 5\n", encoding="utf-8")
            r = run([MEM, "gate"], root, stdin="")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("gate WARNING: existing test changed: tests/test_calc.py (1 line(s) removed or replaced)"
                          "; was `assert 2 + 2 == 4`, now `assert 2 + 2 == 5`", r.stdout)  # the expected value, before and after
            self.assertIn("Review risk: HIGH", run([MEM, "evidence"], root).stdout)
            self.assertNotIn("was `", (root / ".agent-memory/events.jsonl").read_text(encoding="utf-8"))  # the screen only
            # an assertion with no line in its place, and more than two changed assertions: a short text
            body = "".join(f"    assert f({k}) == {k}\n" for k in range(4))
            (root / "tests/test_calc.py").write_text("def test_add():\n" + body, encoding="utf-8")
            self._git(root, "add", "-A")
            self._git(root, "commit", "-q", "-m", "four assertions")
            (root / "tests/test_calc.py").write_text("def test_add():\n    x = 1\n" + body.replace("== 1", "== 9").replace("== 2", "== 8")
                                                     .replace("    assert f(0) == 0\n", "").replace("== 3", "== 7"), encoding="utf-8")
            out = run([MEM, "gate"], root, stdin="").stdout
            self.assertIn("; was `assert f(0) == 0`, now removed; was `assert f(1) == 1`, now `assert f(1) == 9`; and 2 more", out)
            self.assertNotIn("assert f(3) == 7", out)  # two pairs at most for one file

    def test_installer_refuses_the_home_folder_as_a_project(self):
        # `install.py project .` run from the home folder wrote the global Claude Code settings and a CLAUDE.md that
        # each project under home loads; `uninstall` there removes the global skills
        with tempfile.TemporaryDirectory() as t:
            home = Path(t).resolve()
            env = {"HOME": str(home), "USERPROFILE": str(home)}
            for mode in ("project", "uninstall"):
                r = run([INST, mode, home, "--no-upstream", "--profile", "none", "--with-sandbox"], home, env=env)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn("not a project", r.stderr)
                self.assertIn("--force", r.stderr)
            self.assertEqual(sorted(p.name for p in home.iterdir()), [])          # nothing was written
            repo = home / "repo"
            repo.mkdir()
            git_init(repo)
            r = run([INST, "project", repo, "--no-upstream", "--profile", "none"], repo, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)               # a folder under home is a project
            r = run([INST, "project", home, "--no-upstream", "--profile", "none", "--force", "--dry-run"], home, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)               # --force is the way out

    def test_installer_adds_codeowners_and_sandbox_settings_on_request(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            self._git(root, "init", "-q")
            (root / ".github").mkdir()
            (root / ".github/CODEOWNERS").write_text("*.md @docs-team\n", encoding="utf-8")
            base = [INST, "project", root, "--no-upstream", "--profile", "none"]
            self.assertNotEqual(run(base + ["--codeowners", "not an owner"], root).returncode, 0)
            r = run(base + ["--codeowners", "@acme/quality", "--with-sandbox"], root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            owners = (root / ".github/CODEOWNERS").read_text(encoding="utf-8")
            self.assertIn("*.md @docs-team", owners)
            for path in ("/.agent-memory/gate.json", "/.claude/", "/.github/", "/tests/"):
                self.assertIn(f"{path} @acme/quality", owners)
            self.assertIn("branch protection", r.stdout)
            self.assertEqual(run(base + ["--codeowners", "@acme/quality"], root).returncode, 0)   # a second run adds no second block
            self.assertEqual((root / ".github/CODEOWNERS").read_text(encoding="utf-8").count("/tests/ @acme/quality"), 1)
            settings = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings["permissions"]["deny"], [
                "Read(./.env)", "Read(./.env.*)", "Read(./secrets/**)", "Read(~/.ssh/**)", "Read(~/.aws/**)",
                "Bash(git push --force:*)", "Bash(git push -f:*)", "Bash(git push --force-with-lease:*)",
                "Bash(git reset --hard:*)", "Bash(git clean -fd:*)",
            ])
            self.assertIn("SessionStart", settings["hooks"])
            if os.name == "nt":
                self.assertNotIn("sandbox", settings)                 # no sandbox on native Windows
                self.assertIn("not written on Windows", r.stdout)
            else:
                sb = settings["sandbox"]
                self.assertEqual((sb["enabled"], sb["failIfUnavailable"], sb["allowUnsandboxedCommands"]), (True, True, False))
                # a script that the agent writes elsewhere cannot change the checks: the operating system denies the write
                for path in ("./.agent-memory/gate.json", "./.agent-memory/config.json", "./.claude/**", "./.github/workflows/**"):
                    self.assertIn(path, sb["filesystem"]["denyWrite"])
                self.assertTrue(all("*" not in p[:-3] for p in sb["filesystem"]["denyWrite"]))  # Linux: only a trailing /**
                self.assertIn("cannot run again outside the sandbox", r.stdout)
            self.assertEqual(run([INST, "uninstall", root], root).returncode, 0)
            self.assertEqual((root / ".github/CODEOWNERS").read_text(encoding="utf-8"), "*.md @docs-team\n")

    def test_ci_template_audits_dependencies_with_a_pinned_tool(self):
        wf = (PACK / "templates/ci/quality-gate.yml").read_text(encoding="utf-8")
        self.assertIn("\n  audit:\n", wf)
        self.assertRegex(wf, r"pip-audit==\d+\.\d+\.\d+")
        self.assertIn("npm audit --audit-level=high", wf)
        self.assertNotIn("\t", wf)


if __name__ == "__main__":
    unittest.main()
