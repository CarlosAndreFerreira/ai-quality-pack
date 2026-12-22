"""The `feature` command, one function for each action."""
import argparse
import json
import sys
from typing import Dict, List

from .base import STUCK_AFTER, die, ensure, guard_secrets, locked, now
from .runlog import clean, log_event
from .records import is_human, load_features, save_features
from .workspace import code_state_hash, gate_fresh
from .gate import impl_terms
from .review import aggregate_feature_votes, decided_by, open_questions, required_evaluator_runs, tests_confirmed
from .repro import patch_digest
from .evaluator import verdict_evidence_problem


# ---------------------------------------------------------------- feature commands
def feature_extras(a: argparse.Namespace) -> dict:
    """What a person reads before the work. `assumptions`: what the tests take as true and the requirement does not say.
    `questions`: what the requirement does not decide; the work can go on, and the evidence says that no person answered."""
    assumptions = [s.strip() for s in (a.assumption or []) if s.strip()]
    questions = [s.strip() for s in (a.question or []) if s.strip()]
    out: dict = {}
    if assumptions:
        out["assumptions"] = assumptions
    if questions:
        out["questions"] = [{"q": q} for q in questions]
    return out


def feature_person_notes(fid: str, questions: int, tests: bool) -> None:
    """After `feature add`: what the agent must take to the user. An agent cannot do these steps."""
    if questions:
        print(f"{questions} question(s) about the requirement have no answer. Ask the user. The user answers in a terminal: "
              f"memory.py feature answer --id {fid} --n 1 --evidence \"<answer>\". Do not answer them for the user")
    if tests:
        print(f"No person confirmed these tests. Show the user `memory.py feature review --id {fid}`; the user then runs "
              f"`memory.py feature confirm --id {fid}` in a terminal. A test from the requirement alone can read it wrong")


def feature_add(a: argparse.Namespace, fs: List[dict], by_id: Dict[str, dict]) -> None:
    """Record a feature with its criteria, and the tests of the criteria. A feature is never rewritten."""
    if not a.id or not a.desc:
        die("feature add needs --id and --desc")
    if a.id in by_id:
        die(f"feature {a.id} exists; features are never rewritten")
    if not a.criterion:
        die("feature add needs at least one --criterion (testable acceptance criterion, agreed before coding)")
    extras = feature_extras(a)
    guard_secrets(a.desc, *a.criterion, *extras.get("assumptions", []), *[x["q"] for x in extras.get("questions", [])])
    patches = [patch_digest(f) for f in list(a.test_file or []) + list(a.test_patch or [])]
    if not all(patches):
        die("feature add: a --test-file or --test-patch file cannot be read")
    rec = {"id": a.id, "description": a.desc, "criteria": a.criterion, "passes": False,
           "evidence": "", "verified_by": "", "votes": [], "updated": now()}
    if patches:  # tests from the time of the criteria: `repro` with the same files counts as a test written before the change
        rec["recorded_tests"] = patches
        rec["test_files"] = [str(f).replace("\\", "/") for f in list(a.test_file or []) + list(a.test_patch or [])]
    rec.update(extras)
    fs.append(rec)
    save_features(fs, dict(rec, ev="add"))
    named = [(i, impl_terms(c)) for i, c in enumerate(a.criterion, 1) if impl_terms(c)]
    log_event("feature", id=a.id, result="add", criteria=len(a.criterion), criteria_naming_code=len(named) or None)
    print(f"added {a.id} with {len(a.criterion)} criteria" + (f" and {len(patches)} test file(s) recorded" if patches else ""))
    feature_person_notes(a.id, len(extras.get("questions", [])), bool(patches))
    for i, terms in named:
        print(f"WARNING: criterion {i} names code ({', '.join(clean(t, 40) for t in terms[:4])}). "
              "Write what a user or a test can observe, not how the code does it: "
              "a PASS of this criterion shows only that the code is as written.")
    if named:
        print("The `criteria` subagent writes criteria from the requirement, without the implementation.")


def feature_grade(a: argparse.Namespace, fs: List[dict], by_id: Dict[str, dict]) -> None:
    """One verdict for a feature: `pass` needs evidence and a verifier that is not the author."""
    if a.id not in by_id:
        die(f"unknown feature {a.id}")
    req = required_evaluator_runs()
    f = by_id[a.id]
    cur_hash = code_state_hash()
    if a.action == "pass":
        if not a.evidence:
            die("PASS requires --evidence (test names / command output you saw)")
        if not a.verified_by:
            die("PASS requires --verified-by (evaluator | human | ci). The implementer does not grade its own work.")
        if a.verified_by == "self":
            die("--verified-by self is not accepted; run the `evaluator` skill/subagent")
        if a.verified_by == "evaluator" and verdict_evidence_problem("PASS"):
            die(verdict_evidence_problem("PASS"))
        if a.verified_by == "evaluator" and req > 1:
            agg = aggregate_feature_votes(f.get("votes", []), cur_hash, req)
            if agg["status"] != "PASS":
                die(f"{a.id} needs {req} unanimous PASS evaluator votes on the current code "
                    f"(has {agg['pass']} PASS, {agg['fail']} FAIL); use `feature vote`")
    streak = 0 if a.action == "pass" else f.get("fail_streak", 0) + 1
    f.update(passes=a.action == "pass", evidence=a.evidence or "", verified_by=a.verified_by or "",
             fail_streak=streak, updated=now(), graded_hash=cur_hash)
    save_features(fs, dict(f, ev=a.action))
    log_event("feature", id=a.id, result=a.action, verified_by=a.verified_by, fail_streak=streak,
              hash=cur_hash[:12], gate_fresh=gate_fresh())
    print(f"{a.id} -> {'PASS' if f['passes'] else 'FAIL'}" + (f" (failed {streak}× in a row)" if streak else ""))
    if streak >= STUCK_AFTER:
        print(f"STUCK: {a.id} failed {streak}× in a row — stop, set its task to needs-human with the open failures", file=sys.stderr)


def feature_vote(a: argparse.Namespace, fs: List[dict], by_id: Dict[str, dict]) -> None:
    """One independent run of the evaluator. The feature passes only when each required run is a PASS for this code."""
    if not a.id or a.id not in by_id:
        die(f"unknown or missing feature {a.id or '(none)'}")
    if a.verdict not in ("PASS", "FAIL", "UNKNOWN"):
        die("feature vote needs --verdict PASS|FAIL|UNKNOWN")
    if not a.evidence:
        die("feature vote needs --evidence (independent verification command output)")
    guard_secrets(a.evidence, a.evaluator_id or "")
    if verdict_evidence_problem(a.verdict):
        die(verdict_evidence_problem(a.verdict))
    f = by_id[a.id]
    cur_hash = code_state_hash()
    req = required_evaluator_runs()
    votes = list(f.get("votes") or [])
    valid_count = sum(1 for v in votes if v.get("hash") == cur_hash)
    votes.append({"verdict": a.verdict, "evidence": a.evidence,
                  "evaluator_id": a.evaluator_id or f"run-{valid_count + 1}",
                  "hash": cur_hash, "ts": now()})
    agg = aggregate_feature_votes(votes, cur_hash, req)
    vote_summary = {"hash": cur_hash, "required": req, "pass": agg["pass"], "fail": agg["fail"],
                    "unknown": agg["unknown"], "status": agg["status"], "split": agg["split"]}
    streak = 0 if agg["status"] == "PASS" else (f.get("fail_streak", 0) + 1 if a.verdict == "FAIL" else f.get("fail_streak", 0))
    ev_text = "; ".join(v["evidence"] for v in agg["valid"][-req:]) if agg["status"] == "PASS" else a.evidence
    f.update(votes=votes, vote_summary=vote_summary, passes=(agg["status"] == "PASS"),
             evidence=ev_text, verified_by=("evaluator" if agg["status"] == "PASS" else ""),
             fail_streak=streak, updated=now())
    save_features(fs, dict(f, ev="vote"))
    log_event("feature", id=a.id, result="vote", verdict=a.verdict, status=agg["status"],
              votes_pass=agg["pass"], votes_fail=agg["fail"], required=req,
              hash=cur_hash[:12], gate_fresh=gate_fresh())
    if agg["status"] == "PASS":
        print(f"{a.id} -> PASS ({agg['pass']}/{req} unanimous)")
    elif agg["status"] == "FAIL":
        print(f"{a.id} -> FAIL ({agg['fail']}/{agg['total']} fail)")
        if streak >= STUCK_AFTER:
            print(f"STUCK: {a.id} failed {streak}× in a row — stop, set its task to needs-human with the open failures", file=sys.stderr)
    elif agg["status"] == "UNKNOWN":
        print(f"{a.id} -> UNKNOWN (split {agg['pass']} PASS / {agg['fail']} FAIL on current code)")
    else:
        print(f"{a.id} -> PENDING ({agg['pass']}/{req} PASS votes on current code)")


def feature_show(a: argparse.Namespace, fs: List[dict], by_id: Dict[str, dict]) -> None:
    if a.id not in by_id:
        die(f"unknown feature {a.id}")
    print(json.dumps(by_id[a.id], indent=2, ensure_ascii=False))


def feature_answer(a: argparse.Namespace, fs: List[dict], by_id: Dict[str, dict]) -> None:
    """A person answers a question about the requirement. The author of a change does not decide what the
    requirement means: in our measurement, the wrong patches failed on behaviour that the issue did not describe."""
    if a.id not in by_id:
        die(f"unknown feature {a.id}")
    qs = by_id[a.id].get("questions") or []
    if not a.n or a.n < 1 or a.n > len(qs) or not (a.evidence or "").strip():
        die(f"feature answer needs --id, --n (1 to {len(qs)}) and --evidence \"<the answer>\"")
    if not is_human():
        die("a person answers a question about the requirement, in a terminal. Ask the user, then tell the user to run: "
            f"memory.py feature answer --id {a.id} --n {a.n} --evidence \"<answer>\"")
    guard_secrets(a.evidence, a.by or "")
    qs[a.n - 1].update(answer=clean(a.evidence, 400), at=now(), **({"by": clean(a.by, 60)} if a.by else {}))
    by_id[a.id]["updated"] = now()
    save_features(fs, dict(by_id[a.id], ev="answer"))
    log_event("feature", id=a.id, result="answer", open=len(open_questions(by_id[a.id])))
    left = len(open_questions(by_id[a.id]))
    print(f"{a.id}: question {a.n} has an answer; {left} question(s) without an answer")


REVIEW_ASSUMPTIONS = 5  # seen in real use: a sheet with 10 assumptions, in no order, was not read


def feature_review(a: argparse.Namespace, fs: List[dict], by_id: Dict[str, dict]) -> None:
    """The sheet that a person reads before the work: what the tests assume first, then what they check.
    In our measurement, 19 of 42 tests that a model wrote from the requirement alone failed on the correct fix, and
    3 had the same wrong reading of the requirement as the wrong patch. A person finds these before the work."""
    if a.id not in by_id:
        die(f"unknown feature {a.id}")
    f = by_id[a.id]
    out = [f"# {f['id']}: {clean(f.get('description', ''), 200)}", ""]
    if f.get("questions"):
        out += ["## Questions that the requirement does not answer"]
        out += [f"{i}. {clean(x.get('q', ''), 300)}" + (f"\n   Answer ({decided_by(x)}): {clean(x['answer'], 400)}" if x.get("answer")
                                                         else f"\n   No answer. A person runs: memory.py feature answer --id {f['id']} --n {i} --evidence \"<answer>\"")
                for i, x in enumerate(f["questions"], 1)] + [""]
    out += ["## Assumed, not in the requirement (read these first)"]
    assumed = f.get("assumptions") or []
    out += [f"- {clean(s, 300)}" for s in assumed[:REVIEW_ASSUMPTIONS]] or ["- none was recorded. This does not show that the tests assume nothing"]
    if len(assumed) > REVIEW_ASSUMPTIONS:  # a long list is not read: the author gives the most important first
        out.append(f"- and {len(assumed) - REVIEW_ASSUMPTIONS} more, less important by the order of their author: memory.py feature show --id {f['id']}")
    out += ["", "## What must be true (the acceptance criteria)"] + [f"{i}. {clean(c, 300)}" for i, c in enumerate(f.get("criteria") or [], 1)]
    out += ["", "## Test files, recorded before the work"]
    out += [f"- {clean(p, 200)}" for p in f.get("test_files") or []] or ["- none: this feature has no recorded test"]
    c = f.get("tests_confirmed") or {}
    out += ["", "## State"]
    if tests_confirmed(f):
        out.append(f"- confirmed by a person ({decided_by(c)})" + (f": {clean(c['note'], 200)}" if c.get("note") else ""))
    elif f.get("recorded_tests"):
        out.append(f"- not confirmed by a person. A person runs in a terminal: memory.py feature confirm --id {f['id']}")
    else:
        out.append("- nothing to confirm")
    print("\n".join(out))


def feature_confirm(a: argparse.Namespace, fs: List[dict], by_id: Dict[str, dict]) -> None:
    """A person says that the recorded tests check what the requirement means. The result of `verdict` does not change:
    the evidence and the verdict then say that a person confirmed the tests."""
    if a.id not in by_id:
        die(f"unknown feature {a.id}")
    f = by_id[a.id]
    if not f.get("recorded_tests"):
        die(f"{a.id} has no recorded test (`feature add --test-file`): there is nothing to confirm")
    if open_questions(f):  # a test cannot be confirmed as correct while what it must check is not decided
        die(f"{a.id} has {len(open_questions(f))} question(s) about the requirement without an answer (`feature review --id {a.id}`). "
            "Answer them first: a test is not correct while the requirement is not decided")
    if not is_human():
        die("a person confirms the tests, in a terminal. Show the user `memory.py feature review --id " + a.id
            + "`, then tell the user to run: memory.py feature confirm --id " + a.id)
    f["tests_confirmed"] = {"at": now(), "tests": list(f["recorded_tests"]), **({"note": clean(a.evidence, 300)} if a.evidence else {}),
                            **({"by": clean(a.by, 60)} if a.by else {})}
    f["updated"] = now()
    save_features(fs, dict(f, ev="confirm"))
    log_event("feature", id=a.id, result="confirm")
    print(f"{a.id}: the tests are confirmed by a person. The evidence block and `memory.py verdict` say so from now on")


def feature_list(a: argparse.Namespace, fs: List[dict], by_id: Dict[str, dict]) -> None:
    for f in fs:
        print(f"[{'x' if f.get('passes') else ' '}] {f['id']}: {f['description']}  ({len(f.get('criteria', []))} criteria)")


def cmd_feature(a: argparse.Namespace) -> None:
    ensure()
    with locked():
        fs = load_features()
        by_id = {f["id"]: f for f in fs}
        if a.action == "add":
            feature_add(a, fs, by_id)
        elif a.action in ("pass", "fail"):
            feature_grade(a, fs, by_id)
        elif a.action == "vote":
            feature_vote(a, fs, by_id)
        elif a.action in ("show", "review", "confirm", "answer"):
            {"show": feature_show, "review": feature_review, "confirm": feature_confirm, "answer": feature_answer}[a.action](a, fs, by_id)
        else:
            feature_list(a, fs, by_id)
