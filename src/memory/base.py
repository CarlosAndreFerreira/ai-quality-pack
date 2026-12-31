"""Paths, limits, patterns and the utilities that each other module uses."""
import contextlib
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterator, List


# ---------------------------------------------------------------- paths and limits
SCHEMA = 3
ROOT = Path(os.environ.get("AGENT_MEMORY_DIR", ".agent-memory"))
PROGRESS = ROOT / "progress.md"
ARCHIVE = ROOT / "progress-archive.md"
FEATURES = ROOT / "features.json"
FEATURES_LOG = ROOT / "features.jsonl"
LESSONS = ROOT / "lessons.jsonl"
TASKS = ROOT / "tasks.jsonl"
PROPOSALS = ROOT / "proposals"
LOCK = ROOT / ".lock"
GATE = ROOT / "gate.json"
GATE_PASS = ROOT / ".gate-pass"
RISK_WAIVERS = ROOT / "risk-waivers.jsonl"  # a person reviewed a risk-rule match and wrote why; committed with the change
EVENTS = ROOT / "events.jsonl"   # run log: what happened (ids, outcomes, durations), local and git-ignored
EVENTS_OLD = ROOT / "events.1.jsonl"
EVENTS_LOCK = ROOT / ".events.lock"
PACK_VERSION = "0.11.10"  # the same as .claude-plugin/plugin.json (a test checks it)
CHAIN_START = "0" * 32  # `prev` of the first event of a chain
SESSION = ROOT / ".session"
REPRO = ROOT / ".repro"          # the last verified reproduction: which code it was for
COUNTER = ROOT / ".counterexample"  # the last counterexample that was shown: a command that fails on this code
MUTANTS = ROOT / ".mutants"      # the last run of the mutation tool: which code it was for
REPLAY_BACKUP = ROOT / ".replay-backup.json"  # temporary backup while replaying base tests on new code
# test files, and markers that turn a test off (the gate reports deleted tests and new markers)
TEST_PATH_RE = re.compile(r"(^|/)(tests?|__tests__|specs?)/|(^|/)test_[^/]+\.py$|_test\.(py|go|rs)$"
                          r"|\.(test|spec)\.[cm]?[jt]sx?$|(^|/)[^/]+Tests?\.(java|kt|cs)$")
SKIP_RE = re.compile(r"@(pytest\.mark\.(skip|skipif|xfail)|unittest\.(skip|skipIf|skipUnless|expectedFailure)|Disabled|Ignore)\b"
                     r"|\bpytest\.skip\(|\b(it|test|describe)\.(skip|todo)\(|\bx(it|describe)\(|\bt\.Skip(f|Now)?\(|#\[ignore\]"
                     # a skip for a full module of pytest: one line turns off each test of the file, or files of a folder
                     r"|\bpytestmark\s*=[^\n]*\b(skip|skipif|xfail)\b|\bcollect_ignore(_glob)?\s*\+?=")
EVENTS_MAX = 2_000_000
STUCK_AFTER = 3
ENTRY_RE = re.compile(r"^## \d{4}-\d{2}-\d{2}", re.M)
SECRET_RE = re.compile(
    r"(api[_-]?key\s*[:=]|secret\s*[:=]|password\s*[:=]|BEGIN [A-Z ]*PRIVATE KEY|sk-[A-Za-z0-9]{16,}"
    r"|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|xox[abp]-[A-Za-z0-9-]{10,})",
    re.I,
)
TASK_STATES = ("open", "in-progress", "blocked", "needs-human", "done", "dropped")
DUP_RATIO = 0.82
SETTINGS = Path(".claude/settings.json")
HOOK_SCRIPT_RE = re.compile(r"(\S*?)(\.claude/hooks/[\w.-]+\.py|\.agents/skills/[\w./-]+\.py)")


# ---------------------------------------------------------------- utilities
def run_shell(cmd: str, timeout: float, input=None, capture_output: bool = False, **kw) -> subprocess.CompletedProcess:
    """subprocess.run(cmd, shell=True, ...), but a timeout stops the whole process tree, not only the shell.

    subprocess.run kills only its direct child. An agent CLI started through a shell leaves its own
    children (a local server, a test runner) alive; they keep editing the workspace while it is judged
    and keep the output pipes open, so run would also wait for them."""
    if os.name == "nt":
        kw["creationflags"] = kw.get("creationflags", 0) | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    if capture_output:
        kw["stdout"] = kw["stderr"] = subprocess.PIPE
    if input is not None:
        kw["stdin"] = subprocess.PIPE
    with subprocess.Popen(cmd, shell=True, **kw) as p:
        try:
            out, err = p.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(p)
            out, err = _drain(p)
            raise subprocess.TimeoutExpired(cmd, timeout, output=out, stderr=err) from None
        except BaseException:
            _kill_tree(p)
            raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _kill_tree(p: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        import signal
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    p.kill()


def _drain(p: subprocess.Popen):
    """The output the tree wrote before it was stopped; gives up after 10 s if a process left the group."""
    try:
        return p.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        for f in (p.stdout, p.stderr):
            if f:
                f.close()
        p.wait()
        return None, None


def enter_project_root() -> None:
    """Work from the project root when started in a subfolder (a hook, or an agent after `cd tests`).

    All paths here are relative to the project root. Without this, a call from a subfolder finds no
    .agent-memory/ and reports an empty state.
    """
    if "AGENT_MEMORY_DIR" in os.environ or ROOT.exists():
        return
    # Claude Code sets CLAUDE_PROJECT_DIR; the adapters for other agents set AGENT_PROJECT_DIR; else the git top level
    project = os.environ.get("CLAUDE_PROJECT_DIR") or os.environ.get("AGENT_PROJECT_DIR") or git("rev-parse", "--show-toplevel")
    if project and (Path(project) / ROOT).is_dir():
        os.chdir(project)


def plugin_root() -> Path:
    """The folder of the pack when this script is not a copy in a project."""
    return Path(__file__).resolve().parents[3]


def plugin_note() -> str:
    """One line for the agent when the pack runs as a plugin: the paths in the instructions are not in the project."""
    root = plugin_root()
    if not (root / ".claude-plugin" / "plugin.json").is_file() or Path(".agents/skills/long-horizon/scripts/memory.py").exists():
        return ""
    return (f"The pack runs as a plugin from {root.as_posix()}. Where an instruction names "
            "`python3 .agents/skills/long-horizon/scripts/memory.py`, run `aqp-memory` in its place. "
            f"The other pack scripts are in {root.as_posix()}/skills/<skill>/scripts/.")


def hook_problems() -> List[str]:
    """Hooks of .claude/settings.json that will not run: the script is missing, or its path is relative.

    Claude Code runs a hook in the agent's current directory. A relative script path is not found after
    the agent changes directory, and a Stop hook that does not start does not block: the gate is skipped.
    """
    try:
        hooks = json.loads(SETTINGS.read_text(encoding="utf-8")).get("hooks", {})
        commands = [(event, h.get("command", "")) for event, entries in hooks.items() for e in entries
                    for h in e.get("hooks", []) if h.get("type", "command") == "command"]
    except Exception:
        return []
    out = []
    for event, command in commands:
        for prefix, script in HOOK_SCRIPT_RE.findall(command):
            if not Path(script).is_file():
                out.append(f"{event} hook: script `{script}` is missing, so this hook does nothing. Run the pack installer again.")
            elif "CLAUDE_PROJECT_DIR" not in prefix and "CLAUDE_PROJECT_DIR" not in command.split(script)[0]:
                out.append(f"{event} hook: `{script}` has a relative path. It is skipped when the agent works in "
                           "another folder. Run the pack installer again to repair it.")
    return out


def now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def die(msg: str, code: int = 2) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def guard_secrets(*texts: str) -> None:
    for t in texts:
        if t and SECRET_RE.search(t):
            die("text looks like it contains a secret; rephrase without it")


def ensure() -> None:
    if not ROOT.exists():
        die(f"{ROOT}/ not found — run `memory.py init` first", 3)


@contextlib.contextmanager
def locked(timeout: float = 10.0) -> Iterator[None]:
    """Cross-platform advisory lock (O_EXCL lock file) so parallel agents do not interleave writes.
    AGENT_MEMORY_LOCK_TIMEOUT (seconds) changes how long a writer waits: many writers on a slow machine need more."""
    with contextlib.suppress(ValueError):
        timeout = max(1.0, min(55.0, float(os.environ.get("AGENT_MEMORY_LOCK_TIMEOUT", timeout))))  # below the 60 s of a stale lock
    deadline = time.time() + timeout
    while True:
        try:
            fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            break
        # Windows gives PermissionError, not FileExistsError, while another process deletes the lock file or has it
        # open (seen in CI on 2026-11-24: 1 of 16 parallel writers ended with exit code 1). It means "held": wait.
        except (FileExistsError, PermissionError):
            try:  # stale lock (> 60 s) from a crashed process
                if time.time() - LOCK.stat().st_mtime > 60:
                    LOCK.unlink()
                    continue
            except FileNotFoundError:
                continue
            except PermissionError:
                pass
            if time.time() > deadline:
                die(f"could not acquire {LOCK} (another agent writing?)", 4)
            time.sleep(0.05)
    try:
        yield
    finally:
        for _ in range(40):  # on Windows the delete fails while another process looks at the file: try again
            try:
                LOCK.unlink()
                break
            except FileNotFoundError:
                break
            except PermissionError:
                time.sleep(0.05)


def atomic_write(path: Path, text: str) -> None:
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def append_line(path: Path, obj: dict) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def git(*args: str) -> str:
    """The output of a git command. quotepath: without it git writes a path with an accent as `"test_a\\303\\247..."`, and
    a check that looks for the name of the file does not find it."""
    try:
        return subprocess.run(["git", "-c", "core.quotepath=off", *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=10).stdout.strip()
    except Exception:
        return ""


HASH_COMMENT = {"py", "sh", "bash", "rb", "yml", "yaml", "toml", "pl", "r", "ps1", "mk", "tf", "cfg", "ini"}
SLASH_COMMENT = {"js", "jsx", "ts", "tsx", "mjs", "cjs", "java", "kt", "go", "rs", "c", "h", "cc", "cpp", "hpp",
                 "cs", "swift", "php", "scala", "dart"}
DASH_COMMENT = {"sql", "lua", "hs"}
