"""Is the requirement ready for work?"""
import argparse
import json
import re
import sys
from pathlib import Path

from .base import ROOT
from .runlog import clean, log_event


# ---------------------------------------------------------------- triage (is the requirement ready for work?)
# A cheap first filter for a requirement that cannot be worked on. It is a set of text rules: it finds an empty
# or one-line issue, not a subtle ambiguity. The `triage` subagent reads the repository and does the real check.
TRIAGE_OUTCOME = re.compile(
    r"\b(should|shall|must|expect\w*|instead|so that|in order to|acceptance|wants?|needs? to|actual\w*|returns?|raises?|"
    r"errors?|fails?|failing|crash\w*|traceback|incorrect\w*|wrong\w*|broken|not work\w*|doesn'?t|does not|cannot|can'?t|"
    r"unable|allow\w*|support\w*|ensure|missing|unexpected\w*|add|remove|rename|replace|update|make)\b", re.I)
TRIAGE_BUG = re.compile(r"\b(bug|errors?|crash\w*|fails?|failing|broken|wrong\w*|exception|regression|traceback|incorrect\w*)\b", re.I)
TRIAGE_EVIDENCE = re.compile(r"```|`[^`\n]+`|Traceback|^\s*\d+[.)]\s|\b[\w./-]+\.[A-Za-z]{1,5}\b|\b\w+\(\)|\b\d+\.\d+(\.\d+)?\b", re.M)
TRIAGE_TYPES = (
    ("docs", re.compile(r"\b(docs?|documentation|readme|typo|docstring|comment)\b", re.I)),
    ("ci", re.compile(r"\b(ci|workflow|github actions?|pipeline)\b", re.I)),
    ("build", re.compile(r"\b(build|packag\w+|dependenc\w+|upgrade|bump|compile|install\w*)\b", re.I)),
    ("fix", TRIAGE_BUG),
    ("feature", re.compile(r"\b(add|support|allow|feature|implement|new)\b", re.I)),
)


def triage_text(text: str) -> dict:
    words = re.findall(r"[A-Za-z0-9_]+", text)
    kind = next((name for name, rx in TRIAGE_TYPES if rx.search(text)), "other")
    questions, notes = [], []
    heads = [m.start() for m in re.finditer(r"^#{1,6} .*$", text, re.M)]
    empty = [h for h in re.findall(r"^#{2,6} +(.+?)\s*\n(?=\s*(?:#{1,6} |\Z))", text, re.M)]
    if len(words) < 12 and not (TRIAGE_OUTCOME.search(text) and TRIAGE_EVIDENCE.search(text)):  # short and complete is fine
        questions.append("Describe the change. What happens now, and what must happen after the change?")
    else:
        if len(words) < 40 and not TRIAGE_OUTCOME.search(text) and not TRIAGE_EVIDENCE.search(text):
            questions.append("What must be true when this is done? Give the expected result for one concrete input.")
        if kind == "fix" and len(words) < 60 and not TRIAGE_EVIDENCE.search(text):
            questions.append("How can the problem be seen? Give the steps, the input, or the text of the error.")
    if len(empty) >= 2 and len(heads) >= 2:  # a long text with empty template sections is still workable: a note
        (questions if len(words) < 80 else notes).append(
            "Fill in the empty sections of the template: " + ", ".join(clean(e, 40) for e in empty[:5]) + ".")
    items = len(re.findall(r"^\s*(?:[-*]|\d+[.)])\s+\S", text, re.M))
    if items >= 6:
        notes.append(f"the text has {items} list items: if they are separate changes, use one issue for each")
    if questions == [] and not TRIAGE_EVIDENCE.search(text):
        notes.append("the text names no file, command or identifier: the agent must find the place in the code")
    return {"result": "NEEDS-INFO" if questions else "READY", "type": kind, "words": len(words), "questions": questions, "notes": notes}


def cmd_triage(a: argparse.Namespace) -> None:
    """Exit 0: ready for work. Exit 4: the requirement needs an answer first; the output is the text for the issue."""
    text = Path(a.file).read_text(encoding="utf-8", errors="replace") if a.file else sys.stdin.read()
    t = triage_text(text)
    if ROOT.exists():
        log_event("triage", result=t["result"].lower(), type=t["type"], questions=len(t["questions"]))
    if a.json:
        print(json.dumps(t, indent=2, ensure_ascii=False))
    elif t["questions"]:
        print("### Before work can start on this issue\n")
        print("\n".join(f"- {q}" for q in t["questions"]))
        print("\nThe agent starts when the issue has this information. Edit the issue, then add the label again.")
    else:
        print(f"triage: READY (type: {t['type']}, {t['words']} words)")
    for n in t["notes"]:
        print(f"note: {n}", file=sys.stderr if t["questions"] or a.json else sys.stdout)
    sys.exit(4 if t["questions"] else 0)
