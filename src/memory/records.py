"""The files of the memory: features, lessons and tasks, how they are read, folded and written."""
import contextlib
import datetime as dt
import json
import os
import re
import sys
from typing import Dict, List, Optional

from .base import DUP_RATIO, FEATURES, FEATURES_LOG, LESSONS, ROOT, TASKS, append_line, atomic_write
from .runlog import read_jsonl


# ---------------------------------------------------------------- features
def load_features() -> List[dict]:
    by_id: Dict[str, dict] = {}
    if FEATURES.exists():
        with contextlib.suppress(json.JSONDecodeError):
            for f in json.loads(FEATURES.read_text(encoding="utf-8")):
                if f.get("id"):
                    by_id[f["id"]] = dict(f)
    for e in read_jsonl(FEATURES_LOG):
        fid = e.get("id")
        if not fid:
            continue
        cur = by_id.setdefault(fid, {"id": fid, "description": "", "criteria": [], "passes": False,
                                     "evidence": "", "verified_by": "", "votes": [], "updated": e.get("updated", "")})
        for k in ("description", "criteria", "passes", "evidence", "verified_by", "fail_streak", "updated", "votes", "vote_summary",
                  "recorded_tests", "test_files", "assumptions", "tests_confirmed", "questions"):
            if k in e:
                cur[k] = e[k]
    return list(by_id.values())


def save_features(fs: List[dict], event: Optional[dict] = None) -> None:
    if event:
        append_line(FEATURES_LOG, event)
    atomic_write(FEATURES, json.dumps(fs, indent=2, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- lessons (ACE-style playbook)
def merge_lesson(a: dict, b: dict) -> dict:
    m = dict(a)
    m["count"] = max(a.get("count", 1), b.get("count", 1))
    m["helpful"] = max(a.get("helpful", 0), b.get("helpful", 0))
    m["harmful"] = max(a.get("harmful", 0), b.get("harmful", 0))
    m["seen"] = sorted(set(a.get("seen", [])) | set(b.get("seen", [])))
    m["triggers"] = list(dict.fromkeys(a.get("triggers", []) + b.get("triggers", [])))[-5:]
    if a.get("confirmed") or b.get("confirmed"):
        m["confirmed"] = True
    order = {"active": 0, "promoted": 1, "retired": 2}
    m["status"] = max(a.get("status", "active"), b.get("status", "active"), key=lambda s: order.get(s, 0))
    return m


def load_lessons() -> List[dict]:
    by_key: Dict[str, dict] = {}
    for l in read_jsonl(LESSONS):
        k = l.get("key")
        if k:
            by_key[k] = merge_lesson(by_key[k], l) if k in by_key else l
    return list(by_key.values())


def save_lessons(ls: List[dict]) -> None:
    atomic_write(LESSONS, "".join(json.dumps(l, ensure_ascii=False) + "\n" for l in sorted(ls, key=lambda x: x["key"])))


def lesson_confirmed(l: dict) -> bool:
    """A lesson without an origin is from before origins were recorded: it stays visible."""
    return "origin" not in l or l.get("origin") == "human" or bool(l.get("confirmed"))


def is_human() -> bool:
    """A person at a terminal, or a script that a person set up (AGENT_MEMORY_HUMAN=1). An agent's shell has no terminal.
    This stops an agent from confirming its own lesson by habit. It is not a security boundary."""
    if os.environ.get("AGENT_MEMORY_HUMAN") == "1":
        return True
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def score(l: dict) -> int:
    return l.get("count", 1) + l.get("helpful", 0) - 2 * l.get("harmful", 0)


def similar(rule: str, ls: List[dict]) -> List[dict]:
    import difflib
    r = rule.lower()
    return [l for l in ls if difflib.SequenceMatcher(None, r, l["rule"].lower()).ratio() >= DUP_RATIO]


# ---------------------------------------------------------------- tasks (event-sourced work items)
def load_tasks() -> Dict[str, dict]:
    tasks: Dict[str, dict] = {}
    for e in read_jsonl(TASKS):  # file order = write order (appends happen under the lock)
        tid = e.get("id")
        if not tid:
            continue
        t = tasks.setdefault(tid, {"id": tid, "title": "", "status": "open", "links": [], "notes": [], "created": e.get("ts")})
        if e.get("ev") == "open":
            if t.get("opened"):
                if e.get("title") and e.get("title") != t.get("title"):
                    t["notes"].append(f"{e.get('ts')} ⚠ id collision after a merge: another task '{e['title']}' also used {tid} — re-open it with a new id")
                continue  # duplicate open line from a union merge
            t["opened"] = True
            t.update({k: e[k] for k in ("title", "source", "feature", "base") if e.get(k)})
        if e.get("scope"):
            t["scope"] = list(e["scope"])
        if e.get("scope_added"):  # globs that were added after the task was opened, with the reason
            t.setdefault("scope_added", []).extend({"glob": g, "why": e.get("note") or "", "ts": e.get("ts")} for g in e["scope_added"])
        if e.get("status"):
            t["status"] = e["status"]
        if e.get("note"):
            t["notes"].append(f"{e.get('ts')} {e['note']}")
        if e.get("link"):
            t["links"].append(e["link"])
        if e.get("worktree"):
            t["worktree"] = e["worktree"]
        if e.get("base") and not t.get("base"):
            t["base"] = e["base"]
        t["updated"] = e.get("ts")
    return tasks


def next_task_id(tasks: Dict[str, dict]) -> str:
    nums = [int(m.group(1)) for t in tasks for m in [re.match(r"T-(\d+)$", t)] if m]
    return f"T-{(max(nums) + 1) if nums else 1:04d}"


def task_event(**kw: object) -> None:
    kw["ts"] = dt.datetime.now().isoformat(timespec="seconds")
    append_line(TASKS, {k: v for k, v in kw.items() if v not in (None, "", [])})


GITIGNORE_ENTRIES = ("events.jsonl", "events.1.jsonl", ".events.lock", ".session", ".repro", ".replay-backup.json",
                     ".counterexample", ".mutants", ".stop-chain")


def ensure_gitignore(create: bool = False) -> None:
    if not ROOT.is_dir():
        return
    gi = ROOT / ".gitignore"
    if not gi.exists():
        if not create:
            return
        gi.write_text(".lock\n.*.tmp\n.gate-pass\n.repro\nevals/results/\n", encoding="utf-8")
    text = gi.read_text(encoding="utf-8")
    missing = [x for x in GITIGNORE_ENTRIES if x not in text.splitlines()]
    if missing:  # the run log is local telemetry: it is not committed
        lead = "" if not text or text.endswith("\n") else "\n"  # a last line without a newline stays its own line
        with gi.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(lead + "\n".join(missing) + "\n")
