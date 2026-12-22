"""Tests of the AI Quality Pack: memory.py: records, run log, audit chain, complexity and the structure of its code."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

import test_skills  # noqa: E402  (the module, not the class: its tests are not collected again here)

from support import COMPLEX, EVAL, INST, MEM, PACK, accept_later_tests, run, verdicts_without_records  # noqa: E402


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.assertEqual(run([MEM, "init"], self.d).returncode, 0)

    def tearDown(self):
        self.tmp.cleanup()

    def m(self, *args):
        return run([MEM, *args], self.d)

    def test_feature_contract_and_evaluator_gate(self):
        self.assertEqual(self.m("feature", "add", "--id", "F-1", "--desc", "x").returncode, 2)  # no criteria
        self.assertEqual(self.m("feature", "add", "--id", "F-1", "--desc", "x", "--criterion", "c1").returncode, 0)
        self.assertEqual(self.m("feature", "add", "--id", "F-1", "--desc", "y", "--criterion", "c").returncode, 2)  # immutable
        self.assertEqual(self.m("feature", "pass", "--id", "F-1", "--evidence", "ok").returncode, 2)  # no verifier
        self.assertEqual(self.m("feature", "pass", "--id", "F-1", "--evidence", "ok", "--verified-by", "self").returncode, 2)
        r = self.m("feature", "pass", "--id", "F-1", "--evidence", "ok", "--verified-by", "evaluator")
        self.assertEqual(r.returncode, 2)  # the default: a PASS of the evaluator needs a reproduction that a command verified
        self.assertIn("a PASS needs a reproduction for this code", r.stderr)
        verdicts_without_records(self.d)
        self.assertEqual(self.m("feature", "pass", "--id", "F-1", "--evidence", "ok", "--verified-by", "evaluator").returncode, 0)
        f = json.loads((self.d / ".agent-memory" / "features.json").read_text(encoding="utf-8"))[0]
        self.assertTrue(f["passes"])
        self.assertEqual(f["verified_by"], "evaluator")

    def test_lessons_dedup_vote_recurrence(self):
        r = self.m("lesson", "add", "--key", "await-all", "--rule", "Await every AsyncSession call before returning.")
        self.assertEqual(r.returncode, 0)
        dup = self.m("lesson", "add", "--key", "await-everything", "--rule", "Await every AsyncSession call before returning!")
        self.assertEqual(dup.returncode, 5, dup.stderr)
        self.assertIn("await-all", dup.stderr)
        self.assertIn("count 2", self.m("lesson", "add", "--key", "await-all", "--rule", "x").stdout)
        self.assertEqual(self.m("lesson", "vote", "--key", "await-all", "--vote", "harmful").returncode, 0)
        self.assertEqual(self.m("lesson", "vote", "--key", "await-all", "--vote", "harmful").returncode, 0)
        cands = json.loads(self.m("lesson", "candidates").stdout)
        self.assertEqual(cands[0]["key"], "await-all")
        self.assertIn("more harmful than helpful", self.m("start").stdout)

    def test_union_merge_duplicates_are_folded(self):
        p = self.d / ".agent-memory" / "lessons.jsonl"
        a = {"key": "k-one", "rule": "r", "count": 2, "helpful": 1, "harmful": 0, "seen": ["a"], "status": "active"}
        b = {"key": "k-one", "rule": "r", "count": 3, "helpful": 0, "harmful": 1, "seen": ["b"], "status": "active"}
        p.write_text(json.dumps(a) + "\n<<<<<<< HEAD\n" + json.dumps(b) + "\n", encoding="utf-8")
        out = self.m("lesson", "list").stdout
        self.assertEqual(out.count("k-one"), 1)
        self.assertIn(" 2 [active", out)  # score = 3 + 1 - 2*1

    def test_tasks_needs_human_first_and_resume(self):
        tid = self.m("task", "open", "--title", "Refresh rotation", "--source", "issue #12").stdout.strip()
        self.assertEqual(tid, "T-0001")
        self.assertEqual(self.m("task", "status", "--id", tid, "--status", "needs-human").returncode, 2)  # note required
        self.assertEqual(self.m("task", "status", "--id", tid, "--status", "needs-human", "--note", "Which JWT lib?").returncode, 0)
        t2 = self.m("task", "open", "--title", "Second").stdout.strip()
        self.m("task", "status", "--id", t2, "--status", "in-progress")
        self.m("task", "link", "--id", t2, "--link", "lesson:await-all")
        digest = self.m("start").stdout
        self.assertLess(digest.index("Needs you"), digest.index("Resume"))
        self.assertIn("Which JWT lib?", digest)
        self.assertIn("lesson:await-all", self.m("task", "show", "--id", t2).stdout)

    def test_secrets_refused(self):
        r = self.m("progress", "--done", "set api_key=abc123 in env")
        self.assertEqual(r.returncode, 2)
        r = self.m("lesson", "add", "--key", "tok-leak", "--rule", "use ghp_abcdefghijklmnopqrstuvwx")
        self.assertEqual(r.returncode, 2)

    def test_concurrent_writes_do_not_lose_entries(self):
        def add(i):
            return self.m("task", "open", "--title", f"t{i}").returncode
        # 16 writers wait for one lock. With the default wait of 10 s, the last writers gave up (exit code 4) when the
        # machine had other work: the test checks that no entry is lost, not the speed of the machine.
        with mock.patch.dict(os.environ, {"AGENT_MEMORY_LOCK_TIMEOUT": "50"}), ThreadPoolExecutor(8) as ex:
            codes = list(ex.map(add, range(16)))
        self.assertEqual(codes, [0] * 16)
        listed = self.m("task", "list").stdout.strip().splitlines()
        self.assertEqual(len(listed), 16)
        self.assertEqual(len({l.split()[0] for l in listed}), 16)  # unique ids

    def test_compact(self):
        for i in range(25):
            self.m("progress", "--done", f"step {i}")
        self.assertIn("archived 5", self.m("compact", "--keep", "20").stdout)
        self.assertTrue((self.d / ".agent-memory" / "progress-archive.md").exists())

    def test_start_reminds_to_record_test_file_for_open_features_without_tests(self):
        note = "record failing test(s) before editing"
        self.assertEqual(self.m("feature", "add", "--id", "F-1", "--desc", "x", "--criterion", "c1").returncode, 0)
        self.assertIn(note, self.m("start").stdout)
        cfg = self.d / ".agent-memory" / "config.json"
        cfg.write_text(json.dumps({"verdict_evidence": False}), encoding="utf-8")
        self.assertNotIn(note, self.m("start").stdout)
        cfg.unlink()
        (self.d / "test_f2.py").write_text("assert True\n", encoding="utf-8")
        self.assertEqual(self.m("feature", "pass", "--id", "F-1", "--evidence", "checked", "--verified-by", "human").returncode, 0)
        self.assertEqual(self.m("feature", "add", "--id", "F-2", "--desc", "y", "--criterion", "c2", "--test-file", "test_f2.py").returncode, 0)
        self.assertNotIn(note, self.m("start").stdout)


class ObservabilityTests(unittest.TestCase):
    """The run log (.agent-memory/events.jsonl), `memory.py stats`, the Stop hook's releases, skill-eval transcripts."""

    def _repo(self, t, gate_ok=True):
        root = Path(t)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init"], cwd=root, check=True)
        run([INST, "project", root, "--no-upstream", "--profile", "none", "--with-stop-gate"], root)
        py = sys.executable.replace("\\", "/")
        (root / "ok.flag").write_text("1", encoding="utf-8")
        gate = {"commands": [f'"{py}" -c "import os,sys; sys.exit(0 if os.path.exists(\'ok.flag\') else 1)"']}
        (root / ".agent-memory/gate.json").write_text(json.dumps(gate), encoding="utf-8")
        if not gate_ok:
            (root / "ok.flag").unlink()
        return root

    def _events(self, root):
        f = root / ".agent-memory/events.jsonl"
        return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def test_session_id_from_the_hook_tags_later_events(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            r = run([MEM, "start"], root, stdin=json.dumps({"session_id": "sess-1", "source": "startup"}))
            self.assertIn("<project-memory", r.stdout)
            run([MEM, "gate"], root, stdin="")
            ev = self._events(root)
            self.assertEqual([(e["ev"], e["session"]) for e in ev], [("session_start", "sess-1"), ("gate", "sess-1")])
            self.assertEqual(ev[0]["source"], "startup")
            self.assertEqual(ev[1]["result"], "pass")
            ignored = subprocess.run(["git", "check-ignore", ".agent-memory/events.jsonl", ".agent-memory/.session"],
                                     cwd=root, capture_output=True, text=True).stdout.split()
            self.assertEqual(len(ignored), 2)  # the run log is local, not committed

    def test_a_counterexample_records_what_the_command_printed(self):
        """The command alone does not say whether it failed for the defect it named or for something else. On
        40 hard issues a `regression` counterexample was on 12 wrong patches and on 9 correct ones
        (docs/RESULTS.md); the record without the output does not tell those apart."""
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            py = sys.executable.replace("\\", "/")
            last = lambda: [e for e in self._events(root) if e["ev"] == "counterexample"][-1]
            m = lambda cmd: run([MEM, "counterexample", "--test", cmd], root, stdin="")
            fails = f"""\"{py}\" -c "print('TOTAL-OFF-BY-ONE'); raise SystemExit(1)" """
            self.assertIn("counterexample SHOWN", m(fails).stdout)
            self.assertIn("TOTAL-OFF-BY-ONE", last()["output"])
            passes = f"""\"{py}\" -c "print('nothing wrong here')" """
            m(passes)                            # a command that passes shows no defect: no claim to check later
            self.assertNotIn("output", last())
            leaks = f"""\"{py}\" -c "print('api_key=not-a-real-one'); raise SystemExit(1)" """
            m(leaks)                             # the run log is not a place for a secret
            self.assertNotIn("not-a-real-one", last()["output"])
            self.assertIn("looks like it contains a secret", last()["output"])

    def test_a_repro_records_the_failure_on_the_base(self):
        """A repro claims the change fixed something, and the current code passes: the failure on the base is
        what carries the claim. A file that git does not track is absent from the throw-away worktree, so that
        failure can be a missing dependency and not the defect; the printed line asks the person to check it,
        and without the text nobody can check it afterwards."""
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            py = sys.executable.replace("\\", "/")
            (root / "fix.flag").write_text("1", encoding="utf-8")       # the fix, absent from the base commit
            cmd = (f"""\"{py}\" -c "import os,sys; ok=os.path.exists('fix.flag'); """
                   """print('' if ok else 'ROUNDING-NOT-FIXED'); sys.exit(0 if ok else 1)" """)
            r = run([MEM, "repro", "--test", cmd], root, stdin="")
            self.assertIn("repro VERIFIED", r.stdout, r.stdout + r.stderr)
            ev = [e for e in self._events(root) if e["ev"] == "repro"][-1]
            self.assertIn("ROUNDING-NOT-FIXED", ev["base_output"])
            self.assertNotIn("output", ev)         # the current code passed: no failure of its own to keep

    def test_start_does_not_wait_for_a_stdin_that_stays_open(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            p = subprocess.Popen([sys.executable, str(MEM), "start"], cwd=root, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 env=dict(os.environ, PYTHONIOENCODING="utf-8"))  # as run(): the digest has non-ASCII text
            try:
                p.stdin.write(json.dumps({"session_id": "open-pipe"}).encode())
                p.stdin.flush()
                rc = p.wait(timeout=20)  # stdin is still open: the command must not wait for it
                self.assertEqual(rc, 0, p.stderr.read().decode("utf-8", "replace"))
                self.assertIn(b"<project-memory", p.stdout.read())
                self.assertEqual(self._events(root)[0]["session"], "open-pipe")  # what was written is still used
            finally:
                p.stdin.close()
                p.stdout.close()
                p.stderr.close()

    def test_stats_reports_which_controls_ran_in_each_session(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            self.assertEqual(run([MEM, "init"], root).returncode, 0)
            py = sys.executable.replace("\\", "/")
            m = lambda sid, *a: run([MEM, *a], root, stdin="", env={"AGENT_SESSION_ID": sid})
            start = lambda sid: run([MEM, "start"], root, stdin=json.dumps({"session_id": sid, "source": "startup"}))
            start("s-idle")                      # a session that only started: no control left a record
            start("s-empty")
            self.assertEqual(m("s-empty", "gate").returncode, 1)  # no gate file: the gate checked nothing
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{py}" -c "print(1)"']}), encoding="utf-8")
            start("s-full")
            verdicts_without_records(root)
            m("s-full", "feature", "add", "--id", "F-1", "--desc", "d", "--criterion", "c")
            self.assertEqual(m("s-full", "gate").returncode, 0)
            m("s-full", "feature", "pass", "--id", "F-1", "--evidence", "e", "--verified-by", "evaluator")
            c = json.loads(run([MEM, "stats", "--json"], root).stdout)["coverage"]
            self.assertEqual((c["sessions"], c["gate_checked"], c["ended_green"], c["gate_without_commands"]), (3, 1, 1, 1))
            self.assertEqual((c["criteria"], c["evaluator"], c["repro"], c["no_control"]), (1, 1, 0, 2))
            self.assertEqual(c["sessions_without_control"], ["s-empty", "s-idle"])
            r = run([MEM, "stats"], root)
            self.assertIn("gate ran one command or more: 1 of 3", r.stdout)
            self.assertIn("the gate ran and had no commands: 1 of 3", r.stdout)
            self.assertIn("no control left a record: 2 of 3", r.stdout)
            self.assertEqual(r.returncode, 0)
            r = run([MEM, "stats", "--min-gate-coverage", "0.5"], root)
            self.assertEqual(r.returncode, 1)
            self.assertIn("stats FAILED: the gate ran a command in 1 of 3 sessions", r.stdout)
            self.assertEqual(run([MEM, "stats", "--min-gate-coverage", "0.3"], root).returncode, 0)
            self.assertEqual(run([MEM, "stats", "--json", "--min-gate-coverage", "0.5"], root).returncode, 1)

    def test_gate_and_feature_events_and_stats(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t, gate_ok=False)
            m = lambda *a: run([MEM, *a], root, stdin="", env={"AGENT_SESSION_ID": "s-9"})
            verdicts_without_records(root)
            self.assertEqual(m("gate").returncode, 1)
            m("feature", "add", "--id", "F-1", "--desc", "d", "--criterion", "c")
            m("feature", "fail", "--id", "F-1")
            m("feature", "pass", "--id", "F-1", "--evidence", "e", "--verified-by", "evaluator")  # gate is red
            (root / "ok.flag").write_text("1", encoding="utf-8")
            self.assertEqual(m("gate").returncode, 0)
            m("gate")  # skipped
            m("feature", "add", "--id", "F-2", "--desc", "d", "--criterion", "c")
            m("feature", "pass", "--id", "F-2", "--evidence", "e", "--verified-by", "human")
            m("lesson", "add", "--key", "some-rule", "--rule", "Do the thing every time.")
            m("lesson", "vote", "--key", "some-rule", "--vote", "helpful")
            d = json.loads(m("stats", "--json").stdout)
            self.assertEqual((d["gate"]["runs"], d["gate"]["failed"], d["gate"]["skipped"], d["gate"]["flaky"]), (2, 1, 1, 0))  # code changed between fail and pass -> not flaky
            self.assertEqual(d["gate"]["fail_rate"], 0.5)
            self.assertEqual(d["sessions"], 1)
            self.assertEqual(d["features"]["passed"], 2)
            self.assertEqual(d["features"]["rounds_per_pass"], 1.5)  # F-1 needed 2 rounds, F-2 needed 1
            self.assertEqual(d["features"]["passed_without_green_gate"], ["F-1"])
            self.assertEqual(d["features"]["verified_by"], {"evaluator": 1, "human": 1})
            self.assertEqual((d["lessons"]["added"], d["lessons"]["helpful"]), (1, 1))
            text = m("stats").stdout
            self.assertIn("1 failed (50%)", text)
            self.assertIn("F-1", text)
            fail = [e for e in self._events(root) if e["ev"] == "gate" and e["result"] == "fail"][0]
            cmd = json.loads((root / ".agent-memory/gate.json").read_text(encoding="utf-8"))["commands"][0]
            self.assertTrue(cmd.startswith(fail["failed"].rstrip("…")), fail["failed"])  # bounded to 120 characters

    def test_events_can_be_turned_off_and_never_break_a_command(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self.assertEqual(run([MEM, "gate"], root, stdin="", env={"AGENT_MEMORY_EVENTS": "0"}).returncode, 0)
            self.assertEqual(self._events(root), [])
            (root / ".agent-memory/events.jsonl").mkdir()  # an unwritable log
            self.assertEqual(run([MEM, "gate", "--force"], root, stdin="").returncode, 0)
            self.assertEqual(run([MEM, "event", "--ev", "stop", "--field", "outcome=api_key=abc"], root).returncode, 2)

    def test_stop_hook_records_block_and_release_and_digest_reports_it(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t, gate_ok=False)
            hook = root / ".claude/hooks/gate_on_stop.py"
            self.assertEqual(run([hook], root, stdin=json.dumps({"session_id": "s-1", "stop_hook_active": False})).returncode, 2)
            self.assertEqual(run([hook], root, stdin=json.dumps({"session_id": "s-1", "stop_hook_active": True})).returncode, 0)
            stops = [(e["outcome"], e["session"]) for e in self._events(root) if e["ev"] == "stop"]
            self.assertEqual(stops, [("blocked", "s-1"), ("released-red", "s-1")])
            digest = run([MEM, "start"], root, stdin="").stdout
            self.assertIn("Needs you", digest)
            self.assertIn("without a passing completion gate", digest)
            self.assertIn("1 released without a passing gate", run([MEM, "stats"], root).stdout)
            (root / "ok.flag").write_text("1", encoding="utf-8")
            run([MEM, "gate"], root, stdin="")
            self.assertNotIn("without a passing completion gate", run([MEM, "start"], root, stdin="").stdout)

    def test_release_is_green_only_for_a_pass_on_the_final_code(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            hook = root / ".claude/hooks/gate_on_stop.py"
            release = json.dumps({"session_id": "s-1", "stop_hook_active": True})
            self.assertEqual(run([MEM, "gate"], root, stdin="").returncode, 0)
            self.assertEqual(run([MEM, "gate", "--check"], root, stdin="").returncode, 0)
            (root / "later_edit.py").write_text("x = 1\n", encoding="utf-8")  # after the pass: nothing checked it
            self.assertEqual(run([MEM, "gate", "--check"], root, stdin="").returncode, 1)
            self.assertEqual(run([hook], root, stdin=release).returncode, 0)
            self.assertEqual(run([MEM, "gate"], root, stdin="").returncode, 0)
            self.assertEqual(run([hook], root, stdin=release).returncode, 0)
            stops = [e["outcome"] for e in self._events(root) if e["ev"] == "stop"]
            self.assertEqual(stops, ["released-red", "released-green"])

    def test_require_evaluator_does_not_ask_for_a_verdict_when_no_file_changed(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            gate = root / ".agent-memory/gate.json"
            stop = lambda active: run([root / ".claude/hooks/gate_on_stop.py"], root,
                                      stdin=json.dumps({"session_id": "s-1", "stop_hook_active": active}))
            verdicts_without_records(root)
            gate.write_text(json.dumps(dict(json.loads(gate.read_text(encoding="utf-8")), require_evaluator=True)), encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            subprocess.run(["git", "add", "-f", ".agent-memory/gate.json"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "all"], cwd=root, check=True)
            # a session that changed no file (a question, a plan): the stop does not need the evaluator
            r = run([MEM, "evaluated"], root, stdin="")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("no file changed since the base of the comparison", r.stdout)
            r = stop(False)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([e["result"] for e in self._events(root) if e["ev"] == "evaluated"][-1], "NOCHANGE")
            # one changed file: the stop needs the evaluator again
            (root / "edit.py").write_text("x = 1\n", encoding="utf-8")
            r = stop(False)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("no verdict of the evaluator for this code", r.stderr)

    def test_require_evaluator_makes_the_stop_need_a_pass_of_the_evaluator_for_this_code(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            hook, gate = root / ".claude/hooks/gate_on_stop.py", root / ".agent-memory/gate.json"
            m = lambda *a: run([MEM, *a], root, stdin="")
            stop = lambda active: run([hook], root, stdin=json.dumps({"session_id": "s-1", "stop_hook_active": active}))
            outcomes = lambda: [e["outcome"] for e in self._events(root) if e["ev"] == "stop"]
            verdicts_without_records(root)
            m("feature", "add", "--id", "F-1", "--desc", "x", "--criterion", "c1")
            # without the option nothing changes: the gate passes and the agent stops
            self.assertEqual(m("evaluated", "--is-required").returncode, 1)
            self.assertEqual(m("evaluated", "--if-required").returncode, 0)
            self.assertEqual(m("evaluated").returncode, 4)
            self.assertEqual(stop(False).returncode, 0)
            self.assertEqual(outcomes(), [])
            # with the option, in the committed gate file
            gate.write_text(json.dumps(dict(json.loads(gate.read_text(encoding="utf-8")), require_evaluator=True)), encoding="utf-8")
            subprocess.run(["git", "add", "-f", ".agent-memory/gate.json"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "gate"], cwd=root, check=True)
            self.assertEqual(m("evaluated", "--is-required").returncode, 0)
            r = stop(False)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("The completion gate passed. The stop also needs the evaluator", r.stderr)
            self.assertIn("no verdict of the evaluator for this code", r.stderr)
            self.assertIn("give the complete answer to the task again", r.stderr)
            # the same code and the same state as at the block: a second block says nothing new, so the stop goes on
            self.assertEqual(stop(True).returncode, 0)
            self.assertEqual(outcomes(), ["blocked-evaluator", "released-red"])
            self.assertFalse((root / ".agent-memory/.stop-chain").exists())
            # the agent has work to do after a block: while the code changes, 3 blocks in one chain, then a release
            self.assertEqual(stop(False).returncode, 2)
            codes = []
            for n in range(3):
                (root / "edit.py").write_text(f"x = {n}\n", encoding="utf-8")
                codes.append(stop(True).returncode)
            self.assertEqual(codes, [2, 2, 0])
            self.assertEqual(outcomes()[2:], ["blocked-evaluator"] * 3 + ["released-red"])
            self.assertFalse((root / ".agent-memory/.stop-chain").exists())
            self.assertEqual(stop(False).returncode, 2)          # a new chain of stops blocks again
            # an edit of the gate file that is not committed does not turn the check off
            gate.write_text(json.dumps(dict(json.loads(gate.read_text(encoding="utf-8")), require_evaluator=False)), encoding="utf-8")
            self.assertEqual(m("evaluated", "--is-required").returncode, 0)
            subprocess.run(["git", "checkout", "-q", "--", ".agent-memory/gate.json"], cwd=root, check=True)
            # a grade of a person is not a verdict of the evaluator; a PASS of the evaluator for this code is
            m("feature", "pass", "--id", "F-1", "--evidence", "read it", "--verified-by", "human")
            self.assertEqual(m("evaluated").returncode, 4)
            self.assertEqual(m("feature", "pass", "--id", "F-1", "--evidence", "ran the tests", "--verified-by", "evaluator").returncode, 0)
            r = m("evaluated")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("evaluator: PASS for this code (F-1)", r.stdout)
            self.assertEqual(stop(False).returncode, 0)
            self.assertEqual(stop(True).returncode, 0)
            self.assertEqual(outcomes()[-1], "released-green")
            # a change of the code after the verdict needs a new verdict
            (root / "later_edit.py").write_text("x = 1\n", encoding="utf-8")
            r = stop(False)
            self.assertEqual(r.returncode, 2)
            self.assertIn("no verdict of the evaluator for this code", r.stderr)
            # a FAIL of the evaluator for this code: the agent corrects the code, or says that the work is not done
            m("feature", "fail", "--id", "F-1")
            r = m("evaluated")
            self.assertEqual(r.returncode, 4)
            self.assertIn("the evaluator gave FAIL for this code (F-1)", r.stdout)
            self.assertIn("say in your last message that the work is NOT done", r.stdout)
            # a failed gate comes first, and counts in the same chain
            (root / "ok.flag").unlink()
            r = stop(False)
            self.assertEqual(r.returncode, 2)
            self.assertIn("Completion gate failed", r.stderr)
            self.assertEqual((root / ".agent-memory/.stop-chain").read_text(encoding="utf-8").strip(), "1")
            self.assertIn(".stop-chain", (root / ".agent-memory/.gitignore").read_text(encoding="utf-8"))

    def test_require_evaluator_regression_blocks_only_for_no_verdict(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            hook, gate = root / ".claude/hooks/gate_on_stop.py", root / ".agent-memory/gate.json"
            m = lambda *a: run([MEM, *a], root, stdin="", env={"PYTHONDONTWRITEBYTECODE": "1"})
            stop = lambda active: run([hook], root, stdin=json.dumps({"session_id": "s-1", "stop_hook_active": active}))
            outcomes = lambda: [e["outcome"] for e in self._events(root) if e["ev"] == "stop"]
            py = sys.executable.replace("\\", "/")
            verdicts_without_records(root)
            m("feature", "add", "--id", "F-1", "--desc", "x", "--criterion", "c1")
            gate.write_text(json.dumps(dict(json.loads(gate.read_text(encoding="utf-8")), require_evaluator="regression")), encoding="utf-8")
            subprocess.run(["git", "add", "-f", ".agent-memory/gate.json"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "gate"], cwd=root, check=True)
            self.assertEqual(m("evaluated", "--is-required").returncode, 0)
            # no verdict for this code: the stop is blocked, and the message says what blocks in this mode
            r = stop(False)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("no verdict of the evaluator for this code", r.stderr)
            self.assertIn("Only a missing verdict blocks the stop", r.stderr)
            # a FAIL of the evaluator does not block
            m("feature", "fail", "--id", "F-1")
            r = m("evaluated")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("FAIL for this code (F-1): the stop is not blocked", r.stdout)
            self.assertNotIn("passes on the base", r.stdout)
            self.assertIn("what the evaluator found and what it did not verify", r.stdout)
            self.assertEqual(stop(True).returncode, 0)
            self.assertEqual(outcomes(), ["blocked-evaluator", "released-green"])
            # a command that passes on the base and fails on this code: the behaviour changed. The stop is not
            # blocked (it was before 2026-11-25): the reference fix failed such a command in 14 of 18 measured runs
            (root / "broken.py").write_text("x = 1\n", encoding="utf-8")
            check = f'"{py}" -c "import os,sys; sys.exit(1 if os.path.exists(\'broken.py\') else 0)"'
            r = m("counterexample", "--test", check, "--id", "F-1")
            self.assertIn("counterexample SHOWN (regression)", r.stdout, r.stdout + r.stderr)
            shown = [e for e in self._events(root) if e["ev"] == "counterexample"][-1]
            self.assertEqual(len(shown["hash"]), 12)                # a counterexample counts as an evaluation of this code
            m("feature", "fail", "--id", "F-1")
            r = m("evaluated")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("FAIL for this code (F-1): the stop is not blocked", r.stdout)
            self.assertIn("A check that passes on the base fails on this code", r.stdout)
            self.assertIn("a person decides if the request wants it", r.stdout)
            self.assertEqual([e for e in self._events(root) if e["ev"] == "evaluated"][-1]["regression"], True)
            self.assertEqual(stop(True).returncode, 0)
            # the code without the change of behaviour, and a verdict for it: the stop goes on, with no note
            (root / "broken.py").unlink()
            self.assertEqual(m("feature", "pass", "--id", "F-1", "--evidence", "ran the tests", "--verified-by", "evaluator").returncode, 0)
            r = m("evaluated")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("PASS for this code (F-1): the stop is not blocked", r.stdout)
            self.assertNotIn("passes on the base", r.stdout)
            self.assertNotIn("what it did not verify", r.stdout)
            self.assertEqual(stop(False).returncode, 0)
            # the session start says what to do before the change, in this mode
            digest = run([MEM, "start"], root, stdin=json.dumps({"session_id": "s-2", "source": "startup"})).stdout
            self.assertIn("The stop needs the evaluator", digest)
            self.assertIn("Before you change the code: write a test that fails now", digest)
            self.assertIn("A `regression` counterexample does not block", digest)
            # 2 evaluations at most in one session: after them, a change without a verdict does not block
            for n in (1, 2):
                (root / "later.py").write_text(f"x = {n}\n", encoding="utf-8")
                self.assertEqual(stop(False).returncode, 2)
                m("feature", "fail", "--id", "F-1")
                self.assertEqual(m("evaluated").returncode, 0)
            (root / "later.py").write_text("x = 3\n", encoding="utf-8")
            r = m("evaluated")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("this session has 2 evaluations (the limit is 2): the stop is not blocked", r.stdout)
            self.assertIn("Do not start the evaluator again", r.stdout)
            self.assertEqual(stop(False).returncode, 0)
            self.assertEqual([e["result"] for e in self._events(root) if e["ev"] == "evaluated"][-1], "LIMIT")
            # a new session starts the count again
            run([MEM, "start"], root, stdin=json.dumps({"session_id": "s-3", "source": "startup"}))
            self.assertEqual(m("evaluated").returncode, 4)
            # an evaluator that shows a counterexample and records no verdict did run also: it counts
            check = f'"{py}" -c "import os,sys; sys.exit(1 if os.path.exists(\'later.py\') else 0)"'
            for n in (4, 5):
                (root / "later.py").write_text(f"x = {n}\n", encoding="utf-8")
                self.assertIn("counterexample SHOWN", m("counterexample", "--test", check).stdout)
            (root / "later.py").unlink()
            (root / "other.py").write_text("x = 1\n", encoding="utf-8")
            self.assertIn("this session has 2 evaluations", m("evaluated").stdout)
            (root / "other.py").unlink()
            (root / "later.py").write_text("x = 3\n", encoding="utf-8")
            # `true` keeps the first mode: a FAIL blocks
            gate.write_text(json.dumps(dict(json.loads(gate.read_text(encoding="utf-8")), require_evaluator=True)), encoding="utf-8")
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-am", "mode"], cwd=root, check=True)
            (root / "later.py").write_text("x = 1\n", encoding="utf-8")
            m("feature", "fail", "--id", "F-1")
            self.assertEqual(m("evaluated").returncode, 4)

    def test_require_evaluator_lets_the_agent_wait_for_an_evaluator_that_runs_in_the_background(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            hook, gate = root / ".claude/hooks/gate_on_stop.py", root / ".agent-memory/gate.json"
            m = lambda *a: run([MEM, *a], root, stdin="")
            outcomes = lambda: [e["outcome"] for e in self._events(root) if e["ev"] == "stop"]

            def stop(active, **task):
                tasks = [dict({"type": "subagent"}, **task)] if task else []
                return run([hook], root, stdin=json.dumps({"session_id": "s-1", "stop_hook_active": active,
                                                           "background_tasks": tasks}))
            verdicts_without_records(root)
            m("feature", "add", "--id", "F-1", "--desc", "x", "--criterion", "c1")
            gate.write_text(json.dumps(dict(json.loads(gate.read_text(encoding="utf-8")), require_evaluator=True)), encoding="utf-8")
            subprocess.run(["git", "add", "-f", ".agent-memory/gate.json"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "gate"], cwd=root, check=True)
            r = stop(False)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("Wait for the verdict in this turn", r.stderr)
            self.assertIn("evaluated --wait", r.stderr)
            # the evaluator runs in the background: the agent stops to wait, with no block, and the log shows it
            self.assertEqual(stop(True, agent_type="evaluator", status="running").returncode, 0)
            self.assertEqual(stop(False, agent_type="ai-quality-pack:evaluator").returncode, 0)
            self.assertEqual(outcomes(), ["blocked-evaluator", "waiting-evaluator", "waiting-evaluator"])
            self.assertFalse((root / ".agent-memory/.stop-chain").exists())
            # an evaluator that ended, or a different subagent, is not a reason to wait
            self.assertEqual(stop(False, agent_type="evaluator", status="completed").returncode, 2)
            self.assertEqual(stop(False, agent_type="explorer", status="running").returncode, 2)
            # `evaluated --wait` returns when the verdict comes, and at the end of the time when it does not come
            start = time.monotonic()
            r = m("evaluated", "--wait", "2")
            self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
            self.assertGreaterEqual(time.monotonic() - start, 2)
            waiting = subprocess.Popen([sys.executable, str(MEM), "evaluated", "--wait", "120"], cwd=root, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            try:
                self.assertEqual(m("feature", "pass", "--id", "F-1", "--evidence", "ran the tests", "--verified-by", "evaluator").returncode, 0)
                out = waiting.communicate(timeout=100)[0]
            finally:
                waiting.kill()
            self.assertEqual(waiting.returncode, 0, out)
            self.assertIn("evaluator: PASS for this code (F-1)", out)
            self.assertEqual(stop(False).returncode, 0)

    def test_init_keeps_a_gitignore_line_that_has_no_final_newline(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / ".agent-memory").mkdir()
            (root / ".agent-memory/.gitignore").write_text(".lock\nevals/results/", encoding="utf-8")  # an older install
            self.assertEqual(run([MEM, "init"], root).returncode, 0)
            lines = (root / ".agent-memory/.gitignore").read_text(encoding="utf-8").splitlines()
            for line in ("evals/results/", "events.jsonl", "events.1.jsonl", ".session"):
                self.assertIn(line, lines)

    def test_upgrade_replaces_an_older_hook_script(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            hook = root / ".claude/hooks/gate_on_stop.py"
            hook.write_text("# old copy\n", encoding="utf-8")
            run([INST, "project", root, "--no-upstream", "--profile", "none"], root)
            self.assertEqual(hook.read_text(encoding="utf-8"), "# old copy\n")  # never without --upgrade
            run([INST, "project", root, "--no-upstream", "--profile", "none", "--upgrade"], root)
            self.assertIn("released-red", hook.read_text(encoding="utf-8"))
            self.assertTrue(list((root / ".claude/hooks/.backup").rglob("gate_on_stop.py")))

    def test_skill_eval_keeps_transcripts_and_costs_by_tokens(self):
        agent = ("import json, pathlib\n"
                 "s = pathlib.Path('.agents/skills/tdd-loop/SKILL.md').read_text(encoding='utf-8')\n"
                 "ok = 'EVAL-MARKER' in s\n"
                 "pathlib.Path('result.txt').write_text('pass' if ok else 'fail', encoding='utf-8')\n"
                 "print(json.dumps({'total_cost_usd': 0.3 if ok else 0.1, 'num_turns': 2,\n"
                 "                  'usage': {'input_tokens': 300 if ok else 100, 'output_tokens': 0}}))\n")
        with tempfile.TemporaryDirectory() as t:
            se = test_skills.SkillEvalTests()
            root, py = se._repo(t)
            (root / "json_agent.py").write_text(agent, encoding="utf-8")
            subprocess.run(["git", "add", "json_agent.py"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "agent"], cwd=root, check=True)
            p = se._proposal(root, "- EVAL-MARKER: check this.")
            r = run([EVAL, "run", "--proposal", p, "--repeats", "1", "--agent-cmd", f'"{py}" json_agent.py'], root)
            self.assertIn("VERDICT: IMPROVES", r.stdout, r.stdout + r.stderr)
            self.assertIn("cost ×3.0 (cost_usd)", r.stdout)
            res = root / ".agent-memory/evals/results"
            rec = json.loads(next(res.glob("*-proposal-p.json")).read_text(encoding="utf-8"))
            run1 = rec["per_task"]["TASK-A"]["candidate"][0]
            self.assertEqual((run1["tokens"], run1["cost_usd"], run1["turns"]), (300, 0.3, 2))
            self.assertEqual(rec["summary"]["evolve"]["cost_basis"], "cost_usd")
            log = Path(rec["transcripts"]) if Path(rec["transcripts"]).is_absolute() else root / rec["transcripts"]
            self.assertEqual(len(list(log.glob("*.log"))), 4)
            self.assertIn("total_cost_usd", (log / run1["transcript"]).read_text(encoding="utf-8"))
            # reliability at cost: one line to quote for each variant, and a limit that a person can set
            self.assertIn("reliability at cost, candidate: the run passed on 100% of the tasks (95% CI 34% to 100%); "
                          "$0.3000 for each passed run", r.stdout)
            self.assertIn("reliability at cost, baseline: the run passed on 0% of the tasks", r.stdout)
            self.assertEqual(rec["summary"]["evolve"]["candidate"]["per_pass"], 0.3)
            cmd = [EVAL, "run", "--proposal", p, "--repeats", "1", "--agent-cmd", f'"{py}" json_agent.py']
            r = run([*cmd, "--max-cost-per-pass", "0.25"], root)
            self.assertEqual(r.returncode, 1)
            self.assertIn("VERDICT: INCONCLUSIVE", r.stdout)
            self.assertIn("the candidate costs $0.3000 for each passed run, above the limit of $0.2500", r.stdout)
            self.assertIn("VERDICT: IMPROVES", run([*cmd, "--max-cost-per-pass", "0.35"], root).stdout)


class MemoryAndComplexityTests(unittest.TestCase):
    """A smaller digest, lessons that a person confirms, and the complexity of the change."""

    def _git(self, root, *args):
        r = subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def _repo(self, t):
        root = Path(t)
        self._git(root, "init", "-q", "-b", "main")
        (root / "app.py").write_text(COMPLEX, encoding="utf-8")
        self.assertEqual(run([MEM, "init"], root).returncode, 0)
        self._git(root, "add", "-A")
        self._git(root, "commit", "-q", "-m", "base")
        return root

    def test_a_lesson_from_an_agent_enters_the_digest_only_after_a_person_confirms_it(self):
        human = {"AGENT_MEMORY_HUMAN": "1"}
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            rule = "Close the cursor before the function returns."
            r = run([MEM, "lesson", "add", "--key", "close-cursor", "--rule", rule], root, stdin="")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("after a person confirms it", r.stdout)
            digest = run([MEM, "start"], root, stdin="").stdout
            self.assertNotIn(rule, digest)
            self.assertIn("1 lesson(s) that an agent recorded wait for a person", digest)
            listed = run([MEM, "lesson", "list"], root, stdin="").stdout
            self.assertRegex(listed, r"close-cursor: .*\[not confirmed; by agent at [0-9a-f]{7,}\]")
            r = run([MEM, "lesson", "confirm", "--key", "close-cursor"], root, stdin="")
            self.assertEqual(r.returncode, 2)  # no terminal: an agent cannot confirm by habit
            self.assertIn("a person confirms a lesson", r.stderr)
            r = run([MEM, "lesson", "add", "--key", "other-rule", "--rule", "Name the unit in each log line.", "--by", "human"], root, stdin="")
            self.assertEqual(r.returncode, 2)
            self.assertEqual(run([MEM, "lesson", "confirm", "--key", "close-cursor"], root, stdin="", env=human).returncode, 0)
            digest = run([MEM, "start"], root, stdin="").stdout
            self.assertIn(rule, digest)
            self.assertNotIn("wait for a person", digest)
            r = run([MEM, "lesson", "add", "--key", "other-rule", "--rule", "Name the unit in each log line.", "--by", "human"], root, stdin="", env=human)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Name the unit in each log line.", run([MEM, "start"], root, stdin="").stdout)

    def test_a_lesson_from_before_origins_were_recorded_stays_in_the_digest(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            old = {"key": "old-rule", "kind": "mistake", "rule": "Keep the old rule visible.", "count": 1, "helpful": 0,
                   "harmful": 0, "seen": ["x"], "status": "active"}
            (root / ".agent-memory/lessons.jsonl").write_text(json.dumps(old) + "\n", encoding="utf-8")
            self.assertIn("Keep the old rule visible.", run([MEM, "start"], root, stdin="").stdout)

    def test_the_digest_has_a_size_limit(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            for i in range(30):
                run([MEM, "feature", "add", "--id", f"F-{i}", "--desc", "a feature with a long description " * 5, "--criterion", "c"], root)
            full = run([MEM, "start", "--max-chars", "0", "--features", "30"], root, stdin="").stdout
            self.assertNotIn("the digest was cut", full)
            self.assertGreater(len(full), 4000)
            cut = run([MEM, "start", "--max-chars", "1000", "--features", "30"], root, stdin="").stdout
            self.assertIn("the digest was cut at 1000 of", cut)
            self.assertLess(len(cut), 1700)
            self.assertIn("Ritual:", cut)  # the last line is kept
            default = run([MEM, "start", "--features", "30"], root, stdin="").stdout
            self.assertLess(len(default), 6800)

    def test_complexity_reports_only_what_the_change_made_worse(self):
        grown = COMPLEX + "\n\ndef new_and_complex(a, b, c):\n" + "".join(f"    if a == {i}:\n        return {i}\n" for i in range(7)) + "    return b or c\n"
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self.assertEqual(run([MEM, "complexity", "--max", "5"], root).returncode, 0)  # nothing changed
            (root / "app.py").write_text(grown, encoding="utf-8")
            (root / "extra.py").write_text("def tiny():\n    return 1\n", encoding="utf-8")
            r = run([MEM, "complexity", "--max", "5"], root)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("app.py: `new_and_complex` has complexity 9 (limit 5, new function)", r.stdout)
            self.assertNotIn("old_and_complex", r.stdout)  # over the limit before the change, and not worse
            self.assertNotIn("tiny", r.stdout)
            py = sys.executable.replace("\\", "/")
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{py}" -c "print(1)"'], "max_complexity": 5}), encoding="utf-8")
            r = run([MEM, "gate"], root, stdin="")
            self.assertEqual(r.returncode, 0, r.stdout)  # a warning: a person decides
            self.assertIn("gate WARNING: app.py: `new_and_complex` has complexity 9", r.stdout)

    def test_impact_maps_direct_and_transitive_python_tests(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            (root / "src/pkg").mkdir(parents=True)
            (root / "tests").mkdir()
            (root / "src/pkg/__init__.py").write_text("", encoding="utf-8")
            (root / "src/pkg/core.py").write_text("def calc(x):\n    return x + 1\n", encoding="utf-8")
            (root / "src/pkg/service.py").write_text("from .core import calc\ndef run(x):\n    return calc(x)\n", encoding="utf-8")
            (root / "src/pkg/cycle_a.py").write_text("from . import cycle_b\n", encoding="utf-8")
            (root / "src/pkg/cycle_b.py").write_text("from . import cycle_a\n", encoding="utf-8")
            (root / "tests/test_core.py").write_text("from pkg import (\n    core,\n)\n", encoding="utf-8")
            (root / "tests/test_service.py").write_text("from pkg.service import run\n", encoding="utf-8")
            (root / "tests/test_unrelated.py").write_text("import os\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init"], cwd=root, check=True, capture_output=True)
            r_clean = run([MEM, "impact"], root)
            self.assertEqual(r_clean.returncode, 0, r_clean.stderr)
            self.assertIn("no changed Python files", r_clean.stdout)
            r_json = run([MEM, "impact", "--file", "src/pkg/core.py", "--json"], root)
            self.assertEqual(r_json.returncode, 0, r_json.stderr)
            data = json.loads(r_json.stdout)
            self.assertEqual(data["impacted_tests"], [
                {"path": "tests/test_core.py", "depth": 1},
                {"path": "tests/test_service.py", "depth": 2},
            ])
            self.assertEqual(data["impacted_modules"], [{"path": "src/pkg/service.py", "depth": 1}])
            (root / "src/pkg/core.py").write_text("def calc(x):\n    return x + 2\n", encoding="utf-8")
            (root / "tests/test_unrelated.py").write_text("import os\nassert os\n", encoding="utf-8")
            r_diff = run([MEM, "impact"], root)
            self.assertEqual(r_diff.returncode, 0, r_diff.stderr)
            self.assertIn("tests/test_core.py (direct)", r_diff.stdout)
            self.assertIn("tests/test_service.py (transitive, depth 2)", r_diff.stdout)
            self.assertIn("src/pkg/service.py (direct)", r_diff.stdout)
            self.assertIn("changed tests (1):\n  tests/test_unrelated.py", r_diff.stdout)
            r_cycle = run([MEM, "impact", "--file", "src/pkg/cycle_a.py", "--json"], root)
            self.assertEqual(r_cycle.returncode, 0, r_cycle.stderr)
            self.assertEqual(json.loads(r_cycle.stdout)["impacted_modules"], [{"path": "src/pkg/cycle_b.py", "depth": 1}])
            r_init = run([MEM, "impact", "--file", "src/pkg/__init__.py", "--json"], root)
            self.assertEqual(r_init.returncode, 0, r_init.stderr)
            init_data = json.loads(r_init.stdout)
            self.assertIn({"path": "src/pkg/service.py", "depth": 1}, init_data["impacted_modules"])
            self.assertIn({"path": "tests/test_service.py", "depth": 1}, init_data["impacted_tests"])

    def test_python_profile_gate_has_the_size_and_complexity_limits(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            (root / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
            self.assertEqual(run([INST, "project", root, "--no-upstream"], root).returncode, 0)
            gate = json.loads((root / ".agent-memory/gate.json").read_text(encoding="utf-8"))
            self.assertEqual((gate["max_complexity"], gate["max_changed_lines"]), (10, 400))
            self.assertNotIn("block_test_changes", gate)  # without the guard the install does not block test changes

    def test_install_with_guard_writes_a_gate_that_blocks_test_changes(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            (root / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
            self.assertEqual(run([INST, "project", root, "--no-upstream", "--with-guard"], root).returncode, 0)
            gate = json.loads((root / ".agent-memory/gate.json").read_text(encoding="utf-8"))
            self.assertIs(gate["block_test_changes"], True)


class AuditChainTests(unittest.TestCase):
    """Who wrote each run log line, and the hash chain that `audit --verify` checks."""

    def _repo(self, t):
        root = Path(t)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=root, check=True)
        subprocess.run(["git", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init"], cwd=root, check=True)
        self.assertEqual(run([MEM, "init"], root).returncode, 0)
        py = sys.executable.replace("\\", "/")
        (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{py}" -c "pass"']}), encoding="utf-8")
        return root

    def _lines(self, root):
        return [json.loads(l) for l in (root / ".agent-memory/events.jsonl").read_text(encoding="utf-8").splitlines()]

    def _write(self, root, events):
        (root / ".agent-memory/events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")

    def _some_events(self, root, env=None):
        m = lambda *a: run([MEM, *a], root, stdin="", env=env)
        m("gate")
        m("feature", "add", "--id", "F-1", "--desc", "d", "--criterion", "c")
        m("feature", "fail", "--id", "F-1")
        m("gate", "--force")

    def test_each_line_says_who_ran_it_and_with_which_rules(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            start = json.dumps({"session_id": "s-1", "source": "startup", "model": {"id": "model-x", "display_name": "Model X"}})
            run([MEM, "start"], root, stdin=start, env={"GITHUB_ACTOR": "", "AGENT_ACTOR": "", "AGENT_MODEL": ""})
            run([MEM, "gate"], root, stdin="", env={"GITHUB_ACTOR": "", "AGENT_ACTOR": "", "AGENT_MODEL": ""})
            first, gate = self._lines(root)
            pack = json.loads((PACK / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
            for e in (first, gate):
                self.assertEqual((e["actor"], e["pack"], e["session"]), ("dev@example.com", pack, "s-1"))
            self.assertEqual(gate["model"], "model-x")  # from the hook input of the session start
            self.assertRegex(gate["policy"], r"^[0-9a-f]{12}$")
            self.assertNotIn("policy", first)
            # other rules, other policy hash; the environment names the actor and the model of a CI run
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": ["git --version"], "max_changed_lines": 5}), encoding="utf-8")
            run([MEM, "gate"], root, stdin="", env={"GITHUB_ACTOR": "ci-bot", "AGENT_MODEL": "model-y"})
            last = self._lines(root)[-1]
            self.assertEqual((last["actor"], last["model"]), ("ci-bot", "model-y"))
            self.assertNotEqual(last["policy"], gate["policy"])

    def test_verify_accepts_an_untouched_log_and_finds_each_kind_of_change(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self._some_events(root)
            good = self._lines(root)
            self.assertGreaterEqual(len(good), 4)
            self.assertEqual(good[0]["prev"], "0" * 32)
            self.assertEqual([e["prev"] for e in good[1:]], [e["h"] for e in good[:-1]])
            r = run([MEM, "audit", "--verify"], root)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn(f"audit chain: ok · {len(good)} lines in the chain · head {good[-1]['h']}", r.stdout)
            self.assertIn(f"audit chain: ok · head {good[-1]['h']}", run([MEM, "audit"], root).stdout)

            def broken(events, *args):
                self._write(root, events)
                r = run([MEM, "audit", "--verify", *args], root)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("audit chain: BROKEN", r.stdout)
                return r.stdout

            edited = [dict(e) for e in good]
            fail = next(e for e in edited if e.get("result") == "fail")
            fail["result"] = "pass"  # a failed grading that now says "pass"
            self.assertIn("was changed after it was written", broken(edited))
            self.assertIn("a line was removed or inserted", broken(good[:1] + good[2:]))
            self.assertIn("has no hash", broken(good[:2] + [{"ts": "2026-01-01T00:00:00", "ev": "gate", "result": "pass"}] + good[2:]))
            # a cut at the end leaves a chain that is whole: only the head of an earlier run shows it
            self._write(root, good[:-1])
            self.assertEqual(run([MEM, "audit", "--verify"], root).returncode, 0)
            self.assertIn("lines were removed at the end", broken(good[:-1], "--head", good[-1]["h"]))
            self._write(root, good)
            self.assertEqual(run([MEM, "audit", "--verify", "--head", good[-1]["h"]], root).returncode, 0)
            self.assertIn("BROKEN (run audit --verify)", (self._write(root, good[:1] + good[2:]), run([MEM, "audit"], root).stdout)[1])

    def test_lines_of_an_older_version_come_before_the_chain_and_do_not_break_it(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            self._write(root, [{"ts": "2026-11-11T10:00:00", "ev": "gate", "session": "old", "result": "pass"}] * 2)
            self._some_events(root)
            r = run([MEM, "audit", "--verify"], root)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("2 older lines without a hash", r.stdout)
            self.assertEqual(self._lines(root)[2]["prev"], "0" * 32)

    def test_parallel_writers_and_a_rotated_file_keep_one_chain(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._repo(t)
            with ThreadPoolExecutor(max_workers=8) as ex:
                list(ex.map(lambda i: run([MEM, "event", "--ev", "note", "--field", f"n={i}"], root), range(24)))
            self.assertEqual(len(self._lines(root)), 24)
            self.assertEqual(run([MEM, "audit", "--verify"], root).returncode, 0, run([MEM, "audit", "--verify"], root).stdout)
            # the log is moved to events.1.jsonl when it is large: the chain goes on in the new file
            log = root / ".agent-memory/events.jsonl"
            head = self._lines(root)[-1]["h"]
            os.replace(log, root / ".agent-memory/events.1.jsonl")
            run([MEM, "event", "--ev", "note", "--field", "n=after"], root)
            self.assertEqual(self._lines(root)[0]["prev"], head)
            r = run([MEM, "audit", "--verify"], root)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("25 lines in the chain", r.stdout)

    def test_pack_version_is_the_plugin_version(self):
        version = json.loads((PACK / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
        self.assertIn(f'PACK_VERSION = "{version}"', MEM.read_text(encoding="utf-8"))


class CoreAndRecordsTests(unittest.TestCase):
    """The core install, and a result that comes from records: tests from before the work, verdicts with a command."""

    def _git(self, root, *args):
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, check=True, capture_output=True)

    def _calc(self, t):
        root = Path(t)
        self._git(root, "init", "-q")
        (root / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")  # the defect
        self._git(root, "add", "calc.py")
        self._git(root, "commit", "-q", "-m", "init")
        self.assertEqual(run([MEM, "init"], root).returncode, 0)
        py = sys.executable.replace("\\", "/")
        (root / "test_calc.py").write_text("import calc, sys\nsys.exit(0 if calc.add(2, 2) == 4 else 1)\n", encoding="utf-8")
        test = f'"{py}" test_calc.py'
        (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [test]}), encoding="utf-8")
        m = lambda *a: run([MEM, *a], root, stdin="", env={"PYTHONDONTWRITEBYTECODE": "1"})
        return root, test, m

    def test_default_install_has_the_core_skills_and_full_has_each_skill(self):
        every = sorted(p.name for p in (PACK / "skills").iterdir() if p.is_dir())
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            r = run([INST, "project", root, "--profile", "none"], root)  # no --no-upstream: the core fetches nothing
            self.assertEqual(r.returncode, 0, r.stderr)
            skills = root / ".agents/skills"
            self.assertEqual(sorted(p.name for p in skills.iterdir()), ["evaluator", "long-horizon", "plan-before-code"])
            self.assertIn("core install: long-horizon, evaluator, plan-before-code. Not installed (--full adds them):", r.stdout)
            self.assertNotIn("upstream", r.stdout)
            agents_md = (root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertNotIn("learn-from-mistakes", agents_md)        # no line about a skill that is not there
            self.assertIn("memory.py verdict` prints SUPPORTED", agents_md)
            for agent in ("evaluator.md", "criteria.md", "triage.md"):
                self.assertTrue((root / ".claude/agents" / agent).is_file())
            # a skill that an older install put there is still upgraded, also without --full
            (skills / "tdd-loop").mkdir()
            (skills / "tdd-loop/SKILL.md").write_text("old\n", encoding="utf-8")
            run([INST, "project", root, "--profile", "none", "--upgrade"], root)
            self.assertIn("name: tdd-loop", (skills / "tdd-loop/SKILL.md").read_text(encoding="utf-8"))
            self.assertFalse((skills / "aqp-code-review").exists())
            # an older install has the review skills under names that Claude Code also has. --upgrade moves them
            old = skills / "code-review"
            old.mkdir()
            (old / "SKILL.md").write_text("---\nname: code-review\ndescription: Produces a ranked list of verified findings\n---\n", encoding="utf-8")
            mine = skills / "security-review"       # not from the pack: it stays
            mine.mkdir()
            (mine / "SKILL.md").write_text("---\nname: security-review\ndescription: my own\n---\n", encoding="utf-8")
            r = run([INST, "project", root, "--profile", "none"], root)
            self.assertIn("is the old name of aqp-code-review; --upgrade replaces it", r.stdout)
            self.assertTrue(old.exists())
            r = run([INST, "project", root, "--profile", "none", "--upgrade"], root)
            self.assertIn("renamed:", r.stdout)
            self.assertFalse(old.exists())
            self.assertIn("name: aqp-code-review", (skills / "aqp-code-review/SKILL.md").read_text(encoding="utf-8"))
            self.assertFalse((skills / "aqp-security-review").exists())
            self.assertIn("my own", (mine / "SKILL.md").read_text(encoding="utf-8"))
            old.mkdir()                              # an old copy that no upgrade moved: uninstall removes it
            (old / "SKILL.md").write_text("---\nname: code-review\ndescription: Produces a ranked list of verified findings\n---\n", encoding="utf-8")
            run([INST, "uninstall", root], root)
            self.assertFalse(old.exists())
            self.assertTrue(mine.exists())
            (mine / "SKILL.md").unlink(); mine.rmdir()
            self.assertEqual([p.name for p in skills.iterdir()], [".backup"])  # only the backup of --upgrade stays
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            self.assertEqual(run([INST, "project", root, "--full", "--no-upstream", "--profile", "none"], root).returncode, 0)
            self.assertEqual(sorted(p.name for p in (root / ".agents/skills").iterdir()), every)
            self.assertIn("learn-from-mistakes", (root / "AGENTS.md").read_text(encoding="utf-8"))

    def test_secure_turns_on_the_controls_with_one_option(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
            self.assertEqual(run([INST, "project", root, "--profile", "none", "--secure"], root).returncode, 0)
            settings = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
            self.assertIn("gate_on_stop.py", json.dumps(settings["hooks"]["Stop"]))
            self.assertIn("guard_pack_files.py", json.dumps(settings["hooks"]["PreToolUse"]))
            self.assertTrue(any(".env" in rule for rule in settings["permissions"]["deny"]))  # the read rules of the sandbox option
            self.assertTrue((root / ".github/workflows/quality-gate.yml").is_file())
            self.assertTrue((root / ".claude/hooks/guard_pack_files.py").is_file())

    def test_questions_about_the_requirement_stay_in_the_evidence_until_a_person_answers(self):
        with tempfile.TemporaryDirectory() as t:
            root, test, m = self._calc(t)
            person = lambda *a: run([MEM, *a], root, stdin="", env={"PYTHONDONTWRITEBYTECODE": "1", "AGENT_MEMORY_HUMAN": "1"})
            r = m("feature", "add", "--id", "F-1", "--desc", "add sums", "--criterion", "add(2, 2) gives 4", "--test-file", "test_calc.py",
                  "--question", "What is the result for text and a number?", "--question", "Is a float a valid input?")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("2 question(s) about the requirement have no answer", r.stdout)
            self.assertIn("Do not answer them for the user", r.stdout)
            sheet = m("feature", "review", "--id", "F-1").stdout
            self.assertLess(sheet.index("Questions that the requirement does not answer"), sheet.index("Assumed, not in the requirement"))
            self.assertIn("1. What is the result for text and a number?", sheet)
            self.assertIn("feature answer --id F-1 --n 2", sheet)
            ev = m("evidence").stdout
            self.assertIn("- Requirement: 2 question(s) of F-1 without an answer", ev)
            self.assertIn("the requirement does not decide a part of the behaviour, and no person answered", ev.split("### Not verified")[1])
            r = person("feature", "confirm", "--id", "F-1")          # the tests are not correct while the requirement is open
            self.assertEqual(r.returncode, 2)
            self.assertIn("2 question(s) about the requirement without an answer", r.stderr)
            r = m("feature", "answer", "--id", "F-1", "--n", "1", "--evidence", "an error")
            self.assertEqual(r.returncode, 2)                         # the author of the change does not answer
            self.assertIn("a person answers a question about the requirement", r.stderr)
            self.assertEqual(person("feature", "answer", "--id", "F-1", "--n", "3", "--evidence", "x").returncode, 2)
            self.assertEqual(person("feature", "answer", "--id", "F-1", "--n", "1").returncode, 2)
            self.assertNotIn("Decisions about the requirement", m("evidence").stdout)   # no answer: no decision to show
            r = person("feature", "answer", "--id", "F-1", "--n", "1", "--evidence", "a TypeError", "--by", "ana")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("1 question(s) without an answer", r.stdout)
            self.assertIn("- Requirement: 1 question(s) of F-1 without an answer", m("evidence").stdout)
            self.assertEqual(person("feature", "answer", "--id", "F-1", "--n", "2", "--evidence", "yes").returncode, 0)
            sheet = m("feature", "review", "--id", "F-1").stdout
            self.assertIn("): a TypeError", sheet)
            self.assertIn("Answer (ana, ", sheet)                    # who decided, with the time
            self.assertNotIn("No answer", sheet)
            ev = m("evidence").stdout
            self.assertNotIn("- Requirement:", ev)
            self.assertNotIn("does not decide a part of the behaviour", ev)
            self.assertEqual(person("feature", "confirm", "--id", "F-1", "--by", "ana").returncode, 0)
            self.assertIn("confirmed by a person (ana, ", m("feature", "review", "--id", "F-1").stdout)
            # the decisions are in the evidence, before "Not verified", for the feature with a task that is not closed
            self.assertNotIn("Decisions about the requirement", m("evidence").stdout)   # F-1 has no task and no reproduction
            tid = m("task", "open", "--title", "sums", "--feature", "F-1", "--scope", "calc.py").stdout.strip()
            ev = m("evidence").stdout
            self.assertLess(ev.index("### Decisions about the requirement"), ev.index("### Not verified"))
            self.assertIn("- F-1, question 1: What is the result for text and a number?", ev)
            self.assertIn("  - Answer (ana, ", ev)
            self.assertIn("): a TypeError", ev)
            self.assertIn("- F-1, question 2: Is a float a valid input?", ev)
            self.assertEqual(m("task", "status", "--id", tid, "--status", "done").returncode, 0)
            self.assertNotIn("Decisions about the requirement", m("evidence").stdout)   # the task is closed: not this change
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")  # the fix, with its reproduction
            self.assertEqual(m("repro", "--test", test, "--test-file", "test_calc.py").returncode, 0)
            self.assertIn("- F-1, question 1:", m("evidence").stdout)   # the feature of the verified reproduction
            # the sheet shows the 5 first assumptions, and counts the others
            many = [x for i in range(1, 8) for x in ("--assumption", f"assumption number {i}")]
            m("feature", "add", "--id", "F-3", "--desc", "d", "--criterion", "c", "--test-file", "test_calc.py", *many)
            sheet = m("feature", "review", "--id", "F-3").stdout
            self.assertIn("- assumption number 5", sheet)
            self.assertNotIn("assumption number 6", sheet)
            self.assertIn("- and 2 more, less important by the order of their author: memory.py feature show --id F-3", sheet)
            self.assertIn("assumption number 7", m("feature", "show", "--id", "F-3").stdout)
            # a feature without questions: the evidence has no line about the requirement, as before
            m("feature", "add", "--id", "F-2", "--desc", "d", "--criterion", "c")
            self.assertNotIn("- Requirement:", m("evidence").stdout)

    def test_a_name_of_the_interface_in_a_criterion_is_not_a_name_of_code(self):
        with tempfile.TemporaryDirectory() as t:
            root, test, m = self._calc(t)
            seen = ["the field page_size limits the list to 50 rows",
                    "a request with page_size=0 returns 400",
                    "the token does not reach another host through the custom_url of POST /api/taxes/download-proof",
                    "the response has the header retry_after",
                    "o campo data_inicio aceita uma data no formato ISO"]
            code = ["the write is atomic in db.rs", "parse_config returns an error for an empty file",
                    "Store::save_all() keeps the data and retry_count grows"]
            args = [x for c in seen + code for x in ("--criterion", c)]
            r = m("feature", "add", "--id", "F-1", "--desc", "d", *args)
            self.assertEqual(r.returncode, 0, r.stderr)
            for i in range(1, len(seen) + 1):                         # what a user or a test sees: no warning
                self.assertNotIn(f"criterion {i} names code", r.stdout)
            self.assertIn(f"criterion {len(seen) + 1} names code (db.rs)", r.stdout)
            self.assertIn(f"criterion {len(seen) + 2} names code (parse_config)", r.stdout)
            self.assertIn(f"criterion {len(seen) + 3} names code (Store::save_all, retry_count)", r.stdout)

    def test_repro_names_a_build_directory_of_another_tool_that_the_two_runs_use(self):
        with tempfile.TemporaryDirectory() as t:
            root, test, m = self._calc(t)                           # the defect stays: the test fails on the base and now
            outside = (Path(t).parent / "aqp-shared-build").as_posix()
            fail = f'"{self.py if hasattr(self, "py") else sys.executable.replace(chr(92), "/")}" -c "import os; print(os.getcwd()); raise SystemExit(1)"'
            run_env = lambda cmd, **env: run([MEM, "repro", "--test", cmd], root, stdin="", env={"PYTHONDONTWRITEBYTECODE": "1", **env})
            # an option of the command with an absolute directory outside the repository (cmake, ctest, meson, bazel, dotnet)
            r = run_env(f'{fail} --build "{outside}"')
            self.assertEqual(r.returncode, 1)
            self.assertIn("This result is not reliable: the option --build of the command is set to a directory outside the repository", r.stdout)
            self.assertIn("use a directory in the repository, or a command that compiles again", r.stdout)
            self.assertNotIn("not reliable", run_env(f"{fail} --build build").stdout)        # in the repository: each run has its own
            self.assertNotIn("not reliable", run_env(f"{fail} -B {(root / 'out').as_posix()}").stdout)
            # the file of cargo that names the directory
            (root / ".cargo").mkdir()
            (root / ".cargo/config.toml").write_text(f'[build]\ntarget-dir = "{outside}"\n', encoding="utf-8")
            self.assertIn("not reliable: target-dir in .cargo/config.toml", run_env(fail).stdout)
            (root / ".cargo/config.toml").write_text('[build]\ntarget-dir = "target"\n', encoding="utf-8")
            self.assertNotIn("not reliable", run_env(fail).stdout)
            # a variable of the project, named in config.json
            self.assertNotIn("not reliable", run_env(fail, MY_BUILD_DIR=outside).stdout)
            (root / ".agent-memory/config.json").write_text(json.dumps({"shared_build_env": ["MY_BUILD_DIR"]}), encoding="utf-8")
            r = run_env(fail, MY_BUILD_DIR=outside)
            self.assertIn("not reliable: MY_BUILD_DIR is set to a directory outside the repository", r.stdout)
            self.assertIn("--base-env MY_BUILD_DIR=<another directory>", r.stdout)

    def test_a_person_confirms_the_tests_of_the_criteria_and_the_result_does_not_change(self):
        with tempfile.TemporaryDirectory() as t:
            root, test, m = self._calc(t)
            person = lambda *a: run([MEM, *a], root, stdin="", env={"PYTHONDONTWRITEBYTECODE": "1", "AGENT_MEMORY_HUMAN": "1"})
            r = m("feature", "add", "--id", "F-1", "--desc", "add sums", "--criterion", "add(2, 2) gives 4",
                  "--test-file", "test_calc.py", "--assumption", "the result for two numbers is a number, not text")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("No person confirmed these tests", r.stdout)
            self.assertIn("feature confirm --id F-1", r.stdout)
            sheet = m("feature", "review", "--id", "F-1").stdout     # an agent can show the sheet; it cannot confirm
            self.assertLess(sheet.index("Assumed, not in the requirement"), sheet.index("What must be true"))
            self.assertIn("- the result for two numbers is a number, not text", sheet)
            self.assertIn("1. add(2, 2) gives 4", sheet)
            self.assertIn("- test_calc.py", sheet)
            self.assertIn("not confirmed by a person", sheet)
            r = m("feature", "confirm", "--id", "F-1")
            self.assertEqual(r.returncode, 2)
            self.assertIn("a person confirms the tests, in a terminal", r.stderr)
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")  # the fix
            self.assertEqual(m("repro", "--test", test, "--test-file", "test_calc.py").returncode, 0)
            self.assertEqual(m("gate").returncode, 0)
            v = m("verdict")
            self.assertEqual(v.returncode, 0, v.stdout)              # not confirmed: the result is the same, with a note
            self.assertIn("verdict: SUPPORTED", v.stdout)
            self.assertIn("no person confirmed the tests", v.stdout)
            self.assertIn("tests_confirmed no", v.stdout)
            self.assertIn("No person confirmed the test", m("evidence").stdout)
            r = person("feature", "confirm", "--id", "F-1", "--evidence", "read the sheet")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            v = m("verdict", "--json")
            d = json.loads(v.stdout)
            self.assertEqual((v.returncode, d["verdict"], d["records"]["tests_confirmed"]), (0, "SUPPORTED", "by a person"))
            self.assertNotIn("no person confirmed", d["why"])
            self.assertIn("A person confirmed the test", m("evidence").stdout)
            self.assertIn("confirmed by a person (", m("feature", "review", "--id", "F-1").stdout)
            self.assertEqual(self._events(root, "feature")[-1]["result"], "confirm") if hasattr(self, "_events") else None
            # a feature without a recorded test has nothing to confirm
            m("feature", "add", "--id", "F-2", "--desc", "d", "--criterion", "c")
            r = person("feature", "confirm", "--id", "F-2")
            self.assertEqual(r.returncode, 2)
            self.assertIn("nothing to confirm", r.stderr)
            # the test file changes after the confirmation: it is another test, and the confirmation is not for it
            (root / "test_calc.py").write_text("import calc, sys\nsys.exit(0 if calc.add(1, 1) == 2 else 1)\n", encoding="utf-8")
            self.assertEqual(m("repro", "--test", test, "--test-file", "test_calc.py").returncode, 0)
            m("gate")
            v = m("verdict")
            self.assertEqual(v.returncode, 3, v.stdout)
            self.assertIn("tests_confirmed none", v.stdout)

    def test_a_test_recorded_with_the_criteria_counts_as_written_before_the_change(self):
        with tempfile.TemporaryDirectory() as t:
            root, test, m = self._calc(t)
            # the criteria and their test are recorded first; the code still has the defect
            r = m("feature", "add", "--id", "F-1", "--desc", "add sums", "--criterion", "add(2, 2) == 4", "--test-file", "test_calc.py")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("added F-1 with 1 criteria and 1 test file(s) recorded", r.stdout)
            self.assertEqual(m("feature", "add", "--id", "F-2", "--desc", "d", "--criterion", "c", "--test-file", "missing.py").returncode, 2)
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")  # the fix
            r = m("repro", "--test", test, "--test-file", "test_calc.py")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("not recorded before the change", r.stdout)
            self.assertEqual(m("gate").returncode, 0)
            v = m("verdict")
            self.assertIn("verdict: SUPPORTED", v.stdout)
            self.assertIn("reproduction_test recorded before the change", v.stdout)
            self.assertNotIn("can agree with a wrong change", v.stdout)
            self.assertIn("The test was recorded with the criteria, before the change", m("evidence").stdout)
            self.assertEqual(m("feature", "pass", "--id", "F-1", "--evidence", "repro", "--verified-by", "evaluator").returncode, 0)
            events = [json.loads(l) for l in (root / ".agent-memory/events.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertTrue([e for e in events if e["ev"] == "repro"][-1]["recorded_test"])
            # the test file is changed after it was recorded: it is a test from after the change now
            (root / "test_calc.py").write_text("import calc, sys\nsys.exit(0 if calc.add(1, 1) == 2 else 1)\n", encoding="utf-8")
            r = m("repro", "--test", test, "--test-file", "test_calc.py")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("The test was not recorded before the change (`feature add --test-file`)", r.stdout)
            m("gate")
            v = m("verdict")
            self.assertEqual(v.returncode, 3, v.stdout)              # a test from after the change does not support the result
            self.assertIn("verdict: UNKNOWN", v.stdout)
            self.assertIn("reproduction_test not recorded before the change", v.stdout)
            self.assertIn("such a test can agree with a wrong change", v.stdout)
            r = m("feature", "pass", "--id", "F-1", "--evidence", "repro", "--verified-by", "evaluator")
            self.assertEqual(r.returncode, 2)
            self.assertIn("does not support a PASS", r.stderr)
            self.assertEqual(m("feature", "pass", "--id", "F-1", "--evidence", "read it", "--verified-by", "human").returncode, 0)
            accept_later_tests(root)                                  # a person accepts tests that were written later
            v = m("verdict")
            self.assertEqual(v.returncode, 0, v.stdout)
            self.assertIn("verdict: SUPPORTED", v.stdout)
            self.assertIn("The test was not recorded before the change: it can agree with a wrong change", m("evidence").stdout)

    def test_a_recorded_test_patch_counts_also(self):
        with tempfile.TemporaryDirectory() as t:
            root, test, m = self._calc(t)
            (root / "test_calc.py").unlink()
            patch = ("--- /dev/null\n+++ b/test_calc.py\n@@ -0,0 +1,2 @@\n+import calc, sys\n"
                     "+sys.exit(0 if calc.add(2, 2) == 4 else 1)\n")
            (root / "tests.patch").write_bytes(patch.encode("utf-8"))
            self.assertEqual(m("feature", "add", "--id", "F-1", "--desc", "d", "--criterion", "c", "--test-patch", "tests.patch").returncode, 0)
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            subprocess.run(["git", "apply", "tests.patch"], cwd=root, check=True, capture_output=True)
            r = m("repro", "--test", test, "--test-patch", "tests.patch")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("not recorded before the change", r.stdout)
            (root / "tests.patch").write_bytes(patch.replace("\n", "\r\n").encode("utf-8"))  # the same patch with other line ends
            feats = json.loads((root / ".agent-memory/features.json").read_text(encoding="utf-8"))
            self.assertEqual(len(feats[0]["recorded_tests"]), 1)

    def test_the_evaluator_and_the_criteria_subagent_say_where_the_result_comes_from(self):
        for name in ("agents/evaluator.md", "templates/antigravity/agents/evaluator.md", "skills/evaluator/SKILL.md"):
            text = (PACK / name).read_text(encoding="utf-8")
            for part in ("counterexample --test", "repro --check", "verdict", "A counterexample of type `regression`",
                         '"verdict_evidence": false'):
                self.assertIn(part, text, f"{name}: {part}")
            self.assertNotIn('sets `"verdict_evidence": true`', text)      # it is the default now, not an option to turn on
        criteria = (PACK / "agents/criteria.md").read_text(encoding="utf-8")
        for part in ("Write these tests now, in new test files", "Do not change an existing file", "--test-file <file>"):
            self.assertIn(part, criteria)
        self.assertNotIn("Bash", criteria.split("\n---\n")[0])              # it runs no command
        short, full = run([MEM, "--help"], PACK).stdout, run([MEM, "--help-all"], PACK).stdout
        self.assertIn("These are the core commands", short)
        for name in ("verdict", "counterexample", "repro", "gate"):
            self.assertIn(f"\n    {name} ", short)
        for name in ("factory", "provenance", "gated-run"):
            self.assertNotIn(f"\n    {name} ", short)                 # in --help-all only
            self.assertIn(f"\n    {name} ", full)
            self.assertEqual(run([MEM, name, "--help"], PACK).returncode, 0)  # the command still runs


class OwnCodeTests(unittest.TestCase):
    """The pack's own script: the functions do not grow back to what they were before they were split."""

    # The limits are the numbers after the split of the large functions. Lower them when a function gets simpler;
    # do not raise them: split the function.
    MAX_COMPLEXITY = 30       # the most complex function (it was 71, then 41)
    MAX_ABOVE_25 = 3          # functions with complexity above 25 (they were 13, then 5)
    MAX_LINES = 70            # the longest function, in lines, without `main`, which builds the parser (it was 130)

    @staticmethod
    def _complexity(node):
        import ast
        n = 1
        for x in ast.walk(node):
            if isinstance(x, (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.With, ast.IfExp, ast.comprehension, ast.Assert)):
                n += 1
            elif isinstance(x, ast.BoolOp):
                n += len(x.values) - 1
        return n

    def test_no_function_of_memory_py_is_more_complex_than_the_limit(self):
        import ast
        tree = ast.parse(MEM.read_text(encoding="utf-8"))
        funcs = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name != "main"]  # main builds the parser
        scores = sorted(((self._complexity(f), f.name) for f in funcs), reverse=True)
        self.assertLessEqual(scores[0][0], self.MAX_COMPLEXITY, f"split this function: {scores[0]}")
        above = [s for s in scores if s[0] > 25]
        self.assertLessEqual(len(above), self.MAX_ABOVE_25, f"too many complex functions: {above}")
        longest = max(funcs, key=lambda f: f.end_lineno - f.lineno + 1)
        self.assertLessEqual(longest.end_lineno - longest.lineno + 1, self.MAX_LINES, f"split this function: {longest.name}")

    def test_the_commands_with_actions_have_one_function_for_each_action(self):
        src = MEM.read_text(encoding="utf-8")
        for name in ("feature_add", "feature_grade", "feature_vote", "lesson_new", "lesson_recur", "task_open", "task_worktree",
                     "gate_warnings", "gate_blockers", "gate_checks", "digest_attention", "digest_playbook",
                     "evidence_gate", "evidence_checks", "evidence_grades", "evidence_coverage", "stats_data", "factory_github"):
            self.assertIn(f"\ndef {name}(", src, name)
        local = [l for l in src.splitlines() if l.startswith(("from .", "import memory", "from memory"))]
        self.assertEqual(local, [])  # CI copies this one file from the base branch; an import of a local module would not be there


    def test_each_section_uses_only_the_sections_above_it(self):
        # memory.py is one file (CI copies it from the base branch), built from src/memory/. Its sections are in layers,
        # and the modules follow them: from the utilities at the top to the command line at the end: a section uses only the sections above
        # it, and a cycle between sections cannot come back. Move a shared helper up; do not call down.
        import ast
        src = MEM.read_text(encoding="utf-8")
        marks = [(i + 1, m.group(1)) for i, l in enumerate(src.splitlines()) if (m := re.match(r"# -{10,} (.+)", l))]
        self.assertGreaterEqual(len(marks), 15)

        def rank(lineno):
            return sum(1 for ln, _ in marks if ln <= lineno)

        tree = ast.parse(src)
        defined = {}
        for node in tree.body:
            targets = [node] if isinstance(node, (ast.FunctionDef, ast.ClassDef)) else getattr(node, "targets", [])
            for t in targets:
                # `A, B = 1, 2` also: until the split into modules this test did not see such a constant
                names = [t.name] if hasattr(t, "name") else [x.id for x in ast.walk(t) if isinstance(x, ast.Name)]
                defined.update({name: rank(node.lineno) for name in names})
        upward = sorted({f"{getattr(node, 'name', node.lineno)} uses {x.id} ({marks[defined[x.id] - 1][1]})"
                         for node in tree.body for x in ast.walk(node)
                         if isinstance(x, ast.Name) and defined.get(x.id, 0) > rank(node.lineno)})
        self.assertEqual(upward, [], "a section uses a section below it")


if __name__ == "__main__":
    unittest.main()
