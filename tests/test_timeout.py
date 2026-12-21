"""Tests of the AI Quality Pack: a timeout stops the whole process tree of an agent or check command."""
from __future__ import annotations

import ast
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run as tests.<module> from the root

from support import MEM, PACK, run  # noqa: E402

COPIES = [MEM, PACK / "skills/skill-eval/scripts/skill_eval.py", PACK / "evals/conflict-cases/run_conflict.py",
          PACK / "evals/injection/run_inject.py"]
NAMES = ("run_shell", "_kill_tree", "_drain")

# Starts a grandchild that writes `late.txt` after 2 s, then waits much longer than the timeout.
SPAWNER = ("import subprocess, sys, time\n"
           "subprocess.Popen([sys.executable, '-c', \"import time; time.sleep(2); open('late.txt', 'w').write('x')\"])\n"
           "time.sleep(60)\n")


def helper_source(path: Path, names=NAMES) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    return "\n\n".join(ast.get_source_segment(path.read_text(encoding="utf-8"), n) for n in nodes)


def load_helper():
    ns = {"os": os, "subprocess": subprocess}
    exec(helper_source(MEM), ns)  # noqa: S102 - our own source, read from the repository
    return ns["run_shell"]


class RunShellTests(unittest.TestCase):
    def test_every_script_has_the_same_helper(self):
        # The scripts are installed one by one, so each carries its own copy; the copies must not drift.
        first = helper_source(COPIES[0])
        self.assertEqual(first.count("def "), len(NAMES))
        for path in COPIES[1:]:
            self.assertEqual(helper_source(path), first, path)

    def test_a_command_that_ends_gives_its_output_and_exit_code(self):
        run_shell = load_helper()
        py = sys.executable.replace("\\", "/")
        r = run_shell(f'"{py}" -c "import sys; print(sys.stdin.read().upper()); sys.exit(3)"', timeout=30,
                      input="abc", capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (3, "ABC"))

    def test_a_timeout_also_stops_the_grandchildren(self):
        run_shell = load_helper()
        py = sys.executable.replace("\\", "/")
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "spawner.py").write_text(SPAWNER, encoding="utf-8")
            t0 = time.time()
            with self.assertRaises(subprocess.TimeoutExpired):
                run_shell(f'"{py}" spawner.py', timeout=1, cwd=t, capture_output=True, text=True)
            self.assertLess(time.time() - t0, 15)  # the open pipes of the grandchild must not make it wait
            time.sleep(3)
            self.assertFalse((Path(t) / "late.txt").exists(), "a grandchild outlived the timeout")


class RemoveTreeTests(unittest.TestCase):
    """The scripts that make a git repository for each run remove all of it, on Windows also."""

    def test_the_three_scripts_have_the_same_helper(self):
        first = helper_source(COPIES[1], ("remove_tree",))
        self.assertEqual(first.count("def remove_tree("), 1)
        for path in COPIES[2:]:
            self.assertEqual(helper_source(path, ("remove_tree",)), first, path)
        for path in COPIES[1:]:
            # no other call may leave a repository: `ignore_errors` skips the read-only files of git on Windows
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"rmtree\((wt|ws|base), ignore_errors=True\)", path)

    def test_a_read_only_file_and_a_missing_directory(self):
        ns = {"os": os, "shutil": shutil, "sys": sys}
        exec(helper_source(COPIES[1], ("remove_tree",)), ns)  # noqa: S102 - our own source, read from the repository
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t) / "repo"
            (repo / "objects").mkdir(parents=True)
            (repo / "objects/blob").write_text("x", encoding="utf-8")
            os.chmod(repo / "objects/blob", stat.S_IREAD)             # as git writes its objects
            ns["remove_tree"](repo)
            self.assertFalse(repo.exists())
            ns["remove_tree"](repo)                                   # not there: no error


class GatedRunTimeoutTests(unittest.TestCase):
    def test_gated_run_timeout_stops_the_agents_children(self):
        py = sys.executable.replace("\\", "/")
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "spawner.py").write_text(SPAWNER, encoding="utf-8")
            self.assertEqual(run([MEM, "init"], root).returncode, 0)
            (root / ".agent-memory/gate.json").write_text(json.dumps({"commands": [f'"{py}" -c "pass"']}), encoding="utf-8")
            r = run([MEM, "gated-run", "--agent-cmd", f'"{py}" spawner.py', "--prompt", "x", "--timeout", "1"], root)
            self.assertIn("a timeout after 1s", r.stdout, r.stdout + r.stderr)
            time.sleep(3)
            self.assertFalse((root / "late.txt").exists(), "the agent's child kept running after the timeout")


if __name__ == "__main__":
    unittest.main()
