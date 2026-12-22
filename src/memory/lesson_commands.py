"""The `lesson` command, one function for each action."""
import argparse
import json
import re
from typing import Dict, List

from .base import die, ensure, git, guard_secrets, locked, now
from .runlog import log_event, session_id
from .records import is_human, lesson_confirmed, load_lessons, save_lessons, score, similar


# ---------------------------------------------------------------- lesson commands
def lesson_recur(a: argparse.Namespace, ls: List[dict], by_key: Dict[str, dict]) -> None:
    l = by_key[a.key]
    l["count"] = l.get("count", 1) + 1
    l.setdefault("seen", []).append(now())
    if a.trigger:
        l["triggers"] = (l.get("triggers", []) + [a.trigger])[-5:]
    if l.get("status") == "retired":
        l["status"] = "active"
    print(f"lesson {a.key} recurred → count {l['count']}")
    log_event("lesson", key=a.key, action="recur", count=l["count"])


def lesson_new(a: argparse.Namespace, ls: List[dict], by_key: Dict[str, dict]) -> None:
    """A lesson with a new key. A rule that is near to an older rule is refused: reuse that key."""
    dups = similar(a.rule, ls)
    if dups and not a.force:
        die("similar lesson(s) exist: " + ", ".join(d["key"] for d in dups) +
            " — reuse that --key (recurrence) or pass --force if it is genuinely different", 5)
    if a.by == "human" and not is_human():
        die("--by human is for a person at a terminal. Leave it out: the lesson is recorded as an agent's, "
            "and a person confirms it with `memory.py lesson confirm`")
    ls.append({"key": a.key, "kind": a.kind, "rule": a.rule, "cause": a.cause or "",
               "triggers": [a.trigger] if a.trigger else [], "skill": a.skill or "",
               "count": 1, "helpful": 0, "harmful": 0, "seen": [now()], "status": "active",
               "origin": a.by, "commit": git("rev-parse", "--short", "HEAD").strip(), "session": session_id()})
    print(f"lesson {a.key} recorded ({a.kind})" + ("" if a.by == "human" else
          ". It enters the session digest after a person confirms it: `memory.py lesson confirm --key " + a.key + "`"))
    log_event("lesson", key=a.key, action="add", kind=a.kind)


def lesson_add(a: argparse.Namespace, ls: List[dict], by_key: Dict[str, dict]) -> None:
    """A new lesson, or one more occurrence of a lesson that has this key."""
    if not (a.key and a.rule):
        die("lesson add needs --key and --rule")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,60}", a.key):
        die("--key must be a lowercase slug, e.g. missing-await-in-handler")
    guard_secrets(a.rule, a.trigger or "", a.cause or "")
    if a.key in by_key:
        lesson_recur(a, ls, by_key)
    else:
        lesson_new(a, ls, by_key)
    save_lessons(ls)


def lesson_vote(a: argparse.Namespace, ls: List[dict], by_key: Dict[str, dict]) -> None:
    if a.key not in by_key or a.vote not in ("helpful", "harmful"):
        die("lesson vote needs a known --key and --vote helpful|harmful")
    by_key[a.key][a.vote] = by_key[a.key].get(a.vote, 0) + 1
    save_lessons(ls)
    print(f"{a.key}: +1 {a.vote}")
    log_event("lesson", key=a.key, action="vote", vote=a.vote)


def lesson_confirm(a: argparse.Namespace, ls: List[dict], by_key: Dict[str, dict]) -> None:
    """A person confirms a lesson: only then it enters the session digest."""
    if a.key not in by_key:
        die("lesson confirm needs a known --key")
    if not is_human():
        die("a person confirms a lesson, in a terminal. Tell the user to run: memory.py lesson confirm --key " + a.key)
    by_key[a.key].update(confirmed=True, confirmed_at=now())
    save_lessons(ls)
    print(f"{a.key}: confirmed. It is in the session digest from now on.")
    log_event("lesson", key=a.key, action="confirm")


def lesson_status(a: argparse.Namespace, ls: List[dict], by_key: Dict[str, dict]) -> None:
    if a.key not in by_key or a.status not in ("active", "promoted", "retired"):
        die("lesson status needs a known --key and --status active|promoted|retired")
    by_key[a.key]["status"] = a.status
    save_lessons(ls)
    print(f"{a.key} -> {a.status}")


def lesson_candidates(a: argparse.Namespace, ls: List[dict], by_key: Dict[str, dict]) -> None:
    c = [l for l in ls if l.get("status", "active") == "active"
         and (l.get("count", 1) >= a.threshold or l.get("harmful", 0) > l.get("helpful", 0))]
    print(json.dumps(sorted(c, key=lambda l: -score(l)), indent=2, ensure_ascii=False) if c else "no candidates")


def lesson_list(a: argparse.Namespace, ls: List[dict], by_key: Dict[str, dict]) -> None:
    for l in sorted(ls, key=lambda l: (-score(l), l["key"])):
        print(f"{score(l):>3} [{l.get('status','active'):8}] {l.get('kind','mistake'):8} {l['key']}: {l['rule']}"
              + (f"  (skill: {l['skill']})" if l.get("skill") else "")
              + ("" if lesson_confirmed(l) else f"  [not confirmed; by {l.get('origin', '?')} at {l.get('commit') or '?'}]"))


def cmd_lesson(a: argparse.Namespace) -> None:
    ensure()
    with locked():
        ls = load_lessons()
        by_key = {l["key"]: l for l in ls}
        if a.action == "add":
            lesson_add(a, ls, by_key)
        elif a.action == "vote":
            lesson_vote(a, ls, by_key)
        elif a.action == "confirm":
            lesson_confirm(a, ls, by_key)
        elif a.action == "status":
            lesson_status(a, ls, by_key)
        elif a.action == "candidates":
            lesson_candidates(a, ls, by_key)
        else:
            lesson_list(a, ls, by_key)
