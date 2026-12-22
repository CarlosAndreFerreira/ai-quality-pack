"""The `task` command, one function for each action."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Dict

from .base import ROOT, TASK_STATES, die, ensure, git, guard_secrets, locked
from .runlog import clean, log_event
from .records import load_tasks, next_task_id, task_event


# ---------------------------------------------------------------- task commands
def task_open(a: argparse.Namespace, tasks: Dict[str, dict]) -> None:
    """A new work item, with the commit where the work starts (the base for the gate) and its scope."""
    if not a.title:
        die("task open needs --title")
    scopes = [s.strip() for s in (a.scope or []) if s.strip()]
    guard_secrets(a.title, a.source or "", *scopes)
    tid = next_task_id(tasks)
    if a.id and a.id != tid:  # seen in real use: the id of the command line was dropped, with no message
        print(f"note: the pack gives the id of a new task. --id {clean(a.id, 40)} is not used: the task is {tid}", file=sys.stderr)
    base = git("rev-parse", "--verify", "HEAD") or None
    task_event(ev="open", id=tid, title=a.title, source=a.source, feature=a.feature, status="open",
               base=base, scope=scopes or None)
    log_event("task", action="open", id=tid, base=base, scope=scopes or None)
    print(tid)


def task_list(a: argparse.Namespace, tasks: Dict[str, dict]) -> None:
    for t in sorted(tasks.values(), key=lambda t: t["id"]):
        if a.all or t["status"] not in ("done", "dropped"):
            print(f"{t['id']} [{t['status']:11}] {t['title']}" + (f"  feature={t['feature']}" if t.get("feature") else ""))


def task_status(a: argparse.Namespace, t: dict) -> None:
    if a.status not in TASK_STATES:
        die(f"--status must be one of {', '.join(TASK_STATES)}")
    if a.status in ("blocked", "needs-human") and not a.note:
        die(f"status {a.status} needs --note saying exactly what is needed")
    guard_secrets(a.note or "")
    task_event(ev="status", id=a.id, status=a.status, note=a.note)
    print(f"{a.id} -> {a.status}")


def task_scope(a: argparse.Namespace, t: dict) -> None:
    """Add globs to the scope of a task that is open, with a reason. Seen in real use: the files of an independent
    evaluator were reported as changes outside the scope. The scope of `task open` is not rewritten: the evidence
    block shows each glob that came later, and why, so a wider scope is a thing that a reviewer sees."""
    add = [s.strip() for s in (a.scope or []) if s.strip() and s.strip() not in (t.get("scope") or [])]
    if not add or not (a.note or "").strip():
        die('task scope needs --id, one or more new --scope GLOB, and --note "<why these files are a part of the task>"')
    guard_secrets(a.note, *add)
    task_event(ev="scope", id=t["id"], scope=list(t.get("scope") or []) + add, scope_added=add, note=clean(a.note, 300))
    log_event("task", action="scope", id=t["id"], scope_added=add)
    print(f"{t['id']}: the scope has {len(add)} more glob(s): {', '.join(add)}")


def task_note(a: argparse.Namespace, t: dict) -> None:
    if not a.note:
        die("task note needs --note")
    guard_secrets(a.note)
    task_event(ev="note", id=a.id, note=a.note)
    print("noted")


def task_link(a: argparse.Namespace, t: dict) -> None:
    if not a.link or ":" not in a.link:
        die("task link needs --link kind:value (lesson:x, commit:abc123, pr:URL, feature:F-001, task:T-0002)")
    task_event(ev="link", id=a.id, link=a.link)
    print(f"{a.id} ↔ {a.link}")


def task_worktree(a: argparse.Namespace, t: dict) -> None:
    """A git worktree and a branch for the task: an isolated place to work."""
    top = git("rev-parse", "--show-toplevel")
    if not top:
        die("not a git repository")
    path = str(Path(top).parent / f"{Path(top).name}-{a.id}")
    branch = f"agent/{a.id.lower()}"
    r = subprocess.run(["git", "worktree", "add", "-b", branch, path], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        die(r.stderr.strip() or "git worktree add failed")
    base = None if t.get("base") else (git("rev-parse", "--verify", "HEAD") or None)
    task_event(ev="worktree", id=a.id, worktree=path, link=f"branch:{branch}", status="in-progress", base=base)
    if base:
        log_event("task", action="worktree", id=a.id, base=base)
    print(f"{a.id}: worktree {path} on branch {branch}")
    print(f"hint: keep ONE shared memory — in the worktree run: export AGENT_MEMORY_DIR={ROOT.resolve()}")


def cmd_task(a: argparse.Namespace) -> None:
    ensure()
    with locked():
        tasks = load_tasks()
        if a.action == "open":
            task_open(a, tasks)
            return
        if a.action == "list":
            task_list(a, tasks)
            return
        if not a.id or a.id not in tasks:
            die("unknown or missing task id")
        t = tasks[a.id]
        if a.action == "status":
            task_status(a, t)
        elif a.action == "scope":
            task_scope(a, t)
        elif a.action == "note":
            task_note(a, t)
        elif a.action == "link":  # chain of recall: lesson:key, commit:sha, pr:url, feature:F-001, task:T-0002
            task_link(a, t)
        elif a.action == "show":
            print(json.dumps(t, indent=2, ensure_ascii=False))
        elif a.action == "worktree":  # isolated worker: own branch + directory
            task_worktree(a, t)
