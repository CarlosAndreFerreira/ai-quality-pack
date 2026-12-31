"""What the code is now, against which base, and the configuration of the gate."""
import contextlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .base import EVENTS, GATE, GATE_PASS, ROOT, TASKS, git
from .runlog import clean, event_hash, git_ok, read_jsonl
from .records import load_tasks


# ---------------------------------------------------------------- workspace state and configuration
def pass_on_record(wh: str) -> bool:
    """True when `.gate-pass` has this workspace hash and the run log agrees: its last gate run is a pass for the same
    code. The marker alone is one line that any program can write, and the gate then skipped its commands. With the
    run log off (AGENT_MEMORY_EVENTS=0) only the marker counts. A log without the run costs one more gate run."""
    try:
        if GATE_PASS.read_text(encoding="utf-8").strip() != wh:
            return False
    except OSError:
        return False
    if os.environ.get("AGENT_MEMORY_EVENTS", "1") == "0":
        return True
    try:
        with EVENTS.open("rb") as fh:  # the end of the log is sufficient: a pass is recent, or the gate runs again
            fh.seek(max(0, fh.seek(0, os.SEEK_END) - 262144))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return False
    for line in reversed(lines):
        with contextlib.suppress(ValueError, AttributeError):
            rec = json.loads(line)
            if rec.get("ev") == "gate" and rec.get("result") in ("pass", "fail"):
                return rec["result"] == "pass" and rec.get("hash") == wh[:16] and rec.get("h") == event_hash(rec)
    return False


def gate_fresh():
    """True when the completion gate passed for exactly this workspace. None when the repo has no gate."""
    return pass_on_record(workspace_hash()) if GATE.exists() else None


def hidden_changes() -> List[str]:
    """Tracked files that differ from the index and that git was told not to look at (`git update-index
    --skip-worktree` or `--assume-unchanged`). `git diff` and `git status` do not show them, so a changed test passed
    the gate with no warning. A file that a sparse checkout left out is not on disk and is not a change."""
    tagged = [(line[0], line[2:]) for line in git("-c", "core.quotepath=off", "ls-files", "-v").splitlines()
              if line[:1] == "S" or line[:1].islower()]
    if not tagged:
        return []
    here = [p for _, p in tagged if Path(p).is_file()][:500]
    sparse = git("config", "core.sparseCheckout").lower() == "true"
    out = [p for tag, p in tagged if not Path(p).exists() and not (tag in "Ss" and sparse)]
    if here:
        index = {}
        for line in git("-c", "core.quotepath=off", "ls-files", "-s", "--", *here).splitlines():
            meta, _, path = line.partition("\t")
            index[path] = meta.split()[1]
        out += [p for p, sha in zip(here, git("hash-object", "--", *here).splitlines()) if index.get(p) != sha]
    return sorted(out)


def add_hidden_changes(h) -> None:
    """Put the hidden changes in a hash of the code: a pass from before such a change does not count for it."""
    for f in hidden_changes():
        h.update(b"hidden\0" + f.encode())
        with contextlib.suppress(OSError):
            h.update(Path(f).read_bytes())


# Files that a run of the code writes, not a person: Python bytecode. When git does not track them and does not ignore
# them, they are not changes of the project. A file of this type that git tracks is not hidden: it is in `git diff`.
GENERATED_RE = re.compile(r"(^|/)__pycache__(/|$)|\.py[co]$")


def untracked_files(generated: bool = False) -> List[str]:
    """Files that git does not track and does not ignore. `generated=True` gives the generated files only."""
    out = []
    for f in git("ls-files", "-o", "--exclude-standard").splitlines():
        if bool(GENERATED_RE.search(f.replace("\\", "/"))) == generated:
            out.append(f)
    return out


_PYCACHE_DIR = ""


def check_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    import tempfile
    """Environment of a check command that the pack runs (gate, repro, counterexample, base tests).

    Python gets a bytecode directory of its own for this run of the pack (PYTHONPYCACHEPREFIX), removed at the end.
    Two reasons. A check must not write `__pycache__` files into the project: they changed the workspace hash and
    looked like changes outside the scope. And Python accepts an old bytecode file when the source has the same size
    and the same second of modification: after a quick edit, a check ran the old code. With a new directory no old
    file is read. A value that the user set stays. `python -I` and `-E` do not read the variable."""
    global _PYCACHE_DIR
    env = dict(os.environ)
    if not env.get("PYTHONPYCACHEPREFIX"):
        if not _PYCACHE_DIR:
            import atexit
            import shutil
            import tempfile
            _PYCACHE_DIR = tempfile.mkdtemp(prefix="aqp-pycache-")
            atexit.register(shutil.rmtree, _PYCACHE_DIR, True)
        env["PYTHONPYCACHEPREFIX"] = _PYCACHE_DIR
    env.update(extra or {})
    return env


def code_state_hash() -> str:
    """Hash of workspace files outside .agent-memory/ and .git/ so evaluator votes bind to exact code."""
    import hashlib
    h = hashlib.sha256()
    root_name = ROOT.as_posix().rstrip("/")
    head = git("rev-parse", "--verify", "HEAD")
    if head:
        h.update(head.encode())
        h.update(b"\0")
        h.update(git("diff", "HEAD", "--", ".", f":(exclude){root_name}").encode())
        for f in sorted(untracked_files()):
            if f == root_name or f.startswith(root_name + "/"):
                continue
            h.update(f.encode())
            with contextlib.suppress(OSError):
                h.update(Path(f).read_bytes())
        add_hidden_changes(h)
        return h.hexdigest()
    files: List[Path] = []
    for p in Path(".").rglob("*"):
        if not p.is_file():
            continue
        rel = p.as_posix().lstrip("./")
        if (rel == root_name or rel.startswith(root_name + "/")
                or rel == ".git" or rel.startswith(".git/") or "/__pycache__/" in f"/{rel}"):
            continue
        files.append(p)
    for p in sorted(files, key=lambda x: x.as_posix()):
        h.update(p.as_posix().encode())
        with contextlib.suppress(OSError):
            h.update(p.read_bytes())
    return h.hexdigest()


def workspace_hash() -> str:
    """Hash of gate.json + HEAD + tracked diff + untracked files (excluding .agent-memory) — unchanged ⇒ gate can be skipped."""
    import hashlib
    h = hashlib.sha256()
    h.update(git("rev-parse", "HEAD").encode())
    # The gate config lives in .agent-memory (excluded below), but changing it must re-run the gate.
    with contextlib.suppress(OSError):
        h.update(GATE.read_bytes())
    h.update(git("diff", "HEAD", "--", ".", f":(exclude){ROOT.as_posix()}").encode())
    for f in sorted(untracked_files()):
        if f.startswith(ROOT.as_posix() + "/"):
            continue
        h.update(f.encode())
        with contextlib.suppress(OSError):
            h.update(Path(f).read_bytes())
    add_hidden_changes(h)
    return h.hexdigest()


def _commit_sha(ref: str) -> str:
    return git("rev-parse", "--verify", f"{ref}^{{commit}}")


def resolve_gate_ref(explicit_ref: Optional[str]) -> Tuple[str, str, List[str]]:
    """(ref, note, warnings) for comparing changes and reading gate.json.

    Precedence: explicit --ref -> AGENT_GATE_REF -> earliest valid active task base (cross-checked with
    events.jsonl and git ancestry) -> merge-base HEAD origin/<default> -> HEAD.
    """
    if explicit_ref:
        return explicit_ref, "", []
    env_ref = os.environ.get("AGENT_GATE_REF")
    if env_ref:
        return env_ref, "", []
    warnings: List[str] = []
    if ROOT.is_dir() and (TASKS.exists() or EVENTS.exists()):
        tasks = load_tasks()
        logged_bases: Dict[str, str] = {}
        with contextlib.suppress(OSError):
            for e in read_jsonl(EVENTS):
                if e.get("ev") == "task" and e.get("id") and e.get("base"):
                    logged_bases.setdefault(str(e["id"]), str(e["base"]))
        candidates: List[Tuple[str, str]] = []
        for t in sorted(tasks.values(), key=lambda x: x["id"]):
            if t.get("status") in ("done", "dropped"):
                continue
            tid = str(t["id"])
            t_base = str(t.get("base") or "")
            e_base = logged_bases.get(tid, "")
            if e_base:
                if t_base != e_base:
                    warnings.append(f"base commit of task {tid} in {TASKS.name} differs from the run log; using {e_base[:12]}")
                cand = e_base
            else:
                cand = t_base
            if not cand:
                continue
            sha = _commit_sha(cand)
            if not sha or not git_ok("merge-base", "--is-ancestor", sha, "HEAD"):
                warnings.append(f"base commit {clean(cand, 12)} of task {tid} is not an ancestor of HEAD; ignored")
                continue
            candidates.append((tid, sha))
        if candidates:
            best_tid, best_sha = candidates[0]
            for tid, sha in candidates[1:]:
                if sha == best_sha:
                    continue
                if git_ok("merge-base", "--is-ancestor", sha, best_sha):
                    best_tid, best_sha = tid, sha
                elif not git_ok("merge-base", "--is-ancestor", best_sha, sha):
                    mb = git("merge-base", best_sha, sha)
                    if mb:
                        best_tid, best_sha = tid, mb
            return best_sha, f"changes compared with {best_sha[:12]} (task {best_tid})", warnings + old_base_warning(best_tid, best_sha, candidates)
    remote_ref = default_remote_ref()
    if remote_ref:
        mb = git("merge-base", "HEAD", remote_ref)
        if mb:
            return mb, f"changes compared with {mb[:12]} ({remote_ref})", warnings
    return "HEAD", "", warnings


def old_base_warning(best_tid: str, best_sha: str, candidates: List[Tuple[str, str]]) -> List[str]:
    """A task that stays open after its work is merged keeps the comparison at its old base: the gate then reports
    the changes of other work as changes outside the scope. Seen in real use: 3 old tasks, 33 files in the warning."""
    newer = [tid for tid, sha in candidates if sha != best_sha]
    if not newer:
        return []
    behind = git("rev-list", "--count", f"{best_sha}..HEAD").strip() or "?"
    return [f"{len(candidates)} tasks are open, and the oldest base sets the comparison: task {best_tid}, {behind} commit(s) "
            f"before HEAD. If the work of {best_tid} is merged, close it (`memory.py task status --id {best_tid} --status done`): "
            "the comparison then starts at the base of the next open task. For one run, name the commit: `gate --ref <commit>`, "
            "`evidence --base <commit>`"]


def default_remote_ref() -> str:
    """The default branch of origin as a local ref (`origin/main`), or "" when the repository has no such ref."""
    ref = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip()
    if ref:
        return ref
    return next((c for c in ("origin/main", "origin/master") if _commit_sha(c)), "")


NEW_GATE_NOTE = "is not committed: the commands of the gate were not reviewed"


def gate_config(ref: str) -> tuple:
    """(config, warning). The agent can write gate.json, so an edit that is not committed does not count:
    the gate runs the version of `ref`. A gate.json that git does not track at `ref` is used as it is."""
    text = GATE.read_text(encoding="utf-8")
    try:
        r = subprocess.run(["git", "show", f"{ref}:./{GATE.as_posix()}"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=10)
    except Exception:
        return json.loads(text), ""
    if r.returncode != 0:  # git does not have the file at `ref`: no person reviewed these commands in a commit
        note = ""
        if git("rev-parse", "--is-inside-work-tree").strip() == "true":
            note = f"{GATE.as_posix()} {NEW_GATE_NOTE}. A person reviews and commits the gate file"
        return json.loads(text), note
    if r.stdout.replace("\r\n", "\n").strip() == text.replace("\r\n", "\n").strip():
        return json.loads(text), ""
    try:
        committed = json.loads(r.stdout)
    except ValueError:
        return json.loads(text), ""
    ref_label = ref[:12] if re.fullmatch(r"[0-9a-fA-F]{40}", ref) else ref
    if ref != "HEAD":
        with contextlib.suppress(Exception):
            hr = subprocess.run(["git", "show", f"HEAD:./{GATE.as_posix()}"], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=10)
            if hr.returncode == 0 and hr.stdout.replace("\r\n", "\n").strip() != r.stdout.replace("\r\n", "\n").strip():
                return committed, (f"{GATE.as_posix()} was committed after {ref_label}: the gate ran the version of {ref_label}. "
                                   "A person reviews and commits a change of the gate")
    return committed, (f"{GATE.as_posix()} differs from {ref_label}: the gate ran the committed version. "
                       "A person reviews and commits a change of the gate")


def changed_repo_files(ref: str) -> List[str]:
    root_name = ROOT.as_posix().rstrip("/")
    paths = set()
    if _commit_sha(ref):
        diff_lines = git("diff", "--name-only", ref, "--", ".", f":(exclude){root_name}").splitlines()
    else:
        diff_lines = (git("diff", "--name-only", "--cached", "--", ".", f":(exclude){root_name}").splitlines()
                      + git("diff", "--name-only", "--", ".", f":(exclude){root_name}").splitlines())
    for p in diff_lines + untracked_files():
        norm = p.strip().replace("\\", "/")
        while norm.startswith("./"):  # not lstrip("./"): that removes the dot of `.github/` and of the memory directory
            norm = norm[2:]
        if not norm or norm == root_name or norm.startswith(root_name + "/") or norm == ".git" or norm.startswith(".git/"):
            continue
        paths.add(norm)
    return sorted(paths)


# Paths that make a change risky to merge without a careful review. A heuristic: it sorts review effort, it proves nothing.
RISK_PATHS = (
    (re.compile(r"(^|/)(\.github/workflows/|\.claude/|\.agents/)|(^|/)\.agent-memory/gate\.json$"), "it changes CI, the hooks or the gate"),
    (re.compile(r"(^|/)((AGENTS|CLAUDE|GEMINI)\.md|\.mcp\.json)$"), "it changes the instructions or the tools of the agent"),
    (re.compile(r"(^|/)migrations?/|\.sql$"), "it changes a database migration or SQL"),
    (re.compile(r"(^|/)(package(-lock)?\.json|pnpm-lock\.yaml|yarn\.lock|requirements[\w.-]*\.txt|pyproject\.toml|uv\.lock|"
                r"poetry\.lock|go\.(mod|sum)|Cargo\.(toml|lock)|Gemfile(\.lock)?|pom\.xml|build\.gradle(\.kts)?)$"),
     "it changes dependencies"),
    (re.compile(r"(^|/)(Dockerfile|docker-compose[\w.-]*\.ya?ml)$|(^|/)(infra|terraform|k8s|helm)/|\.tf$"), "it changes infrastructure"),
    (re.compile(r"auth|secur|crypt|permission|password|credential", re.I), "a path names authentication or security code"),
)


def change_size(ref: str) -> tuple:
    """(files, changed lines, paths) of the tracked change against ref, without the memory directory."""
    files, lines, paths = 0, 0, []
    for row in git("diff", "--numstat", ref, "--", ".", f":(exclude){ROOT.as_posix()}").splitlines():
        parts = row.split("\t")
        if len(parts) != 3:
            continue
        files += 1
        lines += sum(int(x) for x in parts[:2] if x.isdigit())
        paths.append(parts[2])
    return files, lines, paths


CONFIG = ROOT / "config.json"


def load_config() -> dict:
    try:
        d = json.loads(CONFIG.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}
