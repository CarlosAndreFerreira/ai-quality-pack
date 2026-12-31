"""The `event` and `stats` commands."""
import argparse
import json
import re
import sys
from typing import Dict, List

from .base import EVENTS, die, ensure, guard_secrets
from .guard_log import guard_data, period_events, print_guard
from .runlog import clean, log_event


# ---------------------------------------------------------------- run log commands
def cmd_event(a: argparse.Namespace) -> None:
    ensure()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{1,30}", a.ev):
        die("--ev must be a short lowercase name, e.g. stop")
    if a.ev == "guard_mark":
        die("a person judges a block: memory.py guard mark --id <id> --as false-alarm|correct")
    fields = {}
    for f in a.field:
        k, sep, v = f.partition("=")
        if not sep or not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", k) or k in ("ts", "ev", "session"):
            die("--field needs key=value with a lowercase key")
        fields[k] = clean(v, 200)
    guard_secrets(*fields.values())
    log_event(a.ev, **fields)


def control_coverage(evs: List[dict]) -> dict:
    """For each session in the run log: which controls left a record. A session without a record of a control
    is a gap, not a pass: the absence of a failure does not show that something was checked."""
    by: Dict[str, List[dict]] = {}
    for e in evs:
        if e.get("session"):
            by.setdefault(str(e["session"]), []).append(e)
    names = ("gate_checked", "ended_green", "gate_without_commands", "criteria", "evaluator", "repro", "no_control")
    rows = {}
    for sid, es in by.items():
        gates = [e for e in es if e.get("ev") == "gate"]
        # a gate that ran one command or more. A pass with 0 commands (`allow_no_commands`) checked no behaviour
        real = [g for g in gates if (g.get("result") == "pass" and int(g.get("commands") or 0) > 0)
                or (g.get("result") == "fail" and g.get("failed") != "no commands")]
        last = next((g for g in reversed(gates) if g.get("result") in ("pass", "fail")), None)
        feats = [e for e in es if e.get("ev") == "feature"]
        row = {
            "gate_checked": bool(real),
            "ended_green": bool(real) and bool(last) and last.get("result") == "pass",
            "gate_without_commands": not real and any(g.get("failed") == "no commands" or g.get("result") == "pass" for g in gates),
            "criteria": any(f.get("result") == "add" for f in feats),
            "evaluator": any(f.get("verified_by") == "evaluator" or f.get("result") == "vote" for f in feats),
            "repro": any(e.get("ev") == "repro" and e.get("result") == "verified" for e in es),
        }
        row["no_control"] = not (row["gate_checked"] or row["criteria"] or row["evaluator"] or row["repro"])
        rows[sid] = row
    out = {"sessions": len(rows)}
    out.update({n: sum(1 for r in rows.values() if r[n]) for n in names})
    out["sessions_without_control"] = sorted(s for s, r in rows.items() if r["no_control"])[:20]
    return out


def stats_data(evs: List[dict], days: int) -> dict:
    """The numbers of `stats`, from the run log lines of the period."""
    from collections import Counter
    gates = [e for e in evs if e.get("ev") == "gate"]
    ran = [g for g in gates if g.get("result") in ("pass", "fail")]
    failed = [g for g in ran if g["result"] == "fail"]
    secs = sorted(float(g.get("seconds", 0)) for g in ran)
    stops = Counter(e.get("outcome", "?") for e in evs if e.get("ev") == "stop")
    grades = [e for e in evs if e.get("ev") == "feature" and e.get("result") in ("pass", "fail")]
    passes = [g for g in grades if g["result"] == "pass"]
    open_fails: Dict[str, int] = {}
    rounds = []  # evaluator rounds that each pass needed (fails before it + 1)
    for g in grades:
        if g["result"] == "fail":
            open_fails[g.get("id", "?")] = open_fails.get(g.get("id", "?"), 0) + 1
        else:
            rounds.append(open_fails.pop(g.get("id", "?"), 0) + 1)
    repros = Counter(e.get("result", "?") for e in evs if e.get("ev") == "repro")
    lessons = Counter(e.get("action", "?") for e in evs if e.get("ev") == "lesson")
    votes = Counter(e.get("vote", "?") for e in evs if e.get("ev") == "lesson" and e.get("action") == "vote")
    return {
        "days": days, "events": len(evs), "sessions": len({e["session"] for e in evs if e.get("session")}),
        "gate": {"runs": len(ran), "failed": len(failed), "skipped": len(gates) - len(ran),
                 "flaky": sum(1 for g in ran if g.get("flaky")),
                 "fail_rate": round(len(failed) / len(ran), 2) if ran else None,
                 "median_seconds": secs[len(secs) // 2] if secs else None,
                 "fails_by_command": dict(Counter(g.get("failed", "?") for g in failed).most_common(5))},
        "stop_hook": {"blocked": stops["blocked"] + stops["blocked-timeout"], "released_red": stops["released-red"],
                      "released_green": stops["released-green"]},
        "guard": guard_data(evs),
        "features": {"passed": len(passes), "failed_gradings": len(grades) - len(passes),
                     "rounds_per_pass": round(sum(rounds) / len(rounds), 1) if rounds else None,
                     "verified_by": dict(Counter(g.get("verified_by", "?") for g in passes)),
                     "passed_without_green_gate": sorted({g.get("id", "?") for g in passes if g.get("gate_fresh") is False})},
        "repro": {"verified": repros["verified"], "not_verified": sum(repros.values()) - repros["verified"]},
        "lessons": {"added": lessons["add"], "recurred": lessons["recur"], "helpful": votes["helpful"], "harmful": votes["harmful"]},
        "coverage": control_coverage(evs),
    }


def print_stats(data: dict) -> None:
    g, st, f, l = data["gate"], data["stop_hook"], data["features"], data["lessons"]
    print(f"# Run statistics: last {data['days']} days ({data['events']} events, {data['sessions']} sessions)")
    print(f"gate: {g['runs']} runs · {g['failed']} failed" + (f" ({g['fail_rate']:.0%})" if g["runs"] else "")
          + f" · {g['skipped']} skipped (unchanged)"
          + (f" · {g['flaky']} flaky" if g.get("flaky") else "")
          + (f" · median {g['median_seconds']}s" if g["median_seconds"] is not None else ""))
    for c, n in g["fails_by_command"].items():
        print(f"  {n}× failed: {c}")
    print(f"stop hook: {st['blocked']} blocked · {st['released_red']} released without a passing gate")
    print_guard(data["guard"])
    print(f"features: {f['passed']} passed · {f['failed_gradings']} failed gradings"
          + (f" · {f['rounds_per_pass']} evaluator rounds per pass" if f["rounds_per_pass"] is not None else "")
          + (" · verified by: " + ", ".join(f"{k} {v}" for k, v in f["verified_by"].items()) if f["passed"] else ""))
    if f["passed_without_green_gate"]:
        print("  ⚠ marked as passing while the gate was not green for that workspace: " + ", ".join(f["passed_without_green_gate"]))
    if data["repro"]["verified"] + data["repro"]["not_verified"]:
        print(f"reproductions: {data['repro']['verified']} verified · {data['repro']['not_verified']} not verified")
    print(f"lessons: {l['added']} added · {l['recurred']} recurred · votes +{l['helpful']}/-{l['harmful']}")
    c = data["coverage"]
    if c["sessions"]:
        n = c["sessions"]
        print(f"control coverage: {n} sessions (a session without a record is a gap, not a pass)")
        print(f"  gate ran one command or more: {c['gate_checked']} of {n} · last gate result was a pass: {c['ended_green']} of {n}")
        if c["gate_without_commands"]:
            print(f"  ⚠ the gate ran and had no commands: {c['gate_without_commands']} of {n}")
        print(f"  acceptance criteria recorded: {c['criteria']} of {n} · graded by the evaluator: {c['evaluator']} of {n}"
              f" · reproduction verified: {c['repro']} of {n}")
        if c["no_control"]:
            print(f"  ⚠ no control left a record: {c['no_control']} of {n}")


def cmd_stats(a: argparse.Namespace) -> None:
    ensure()
    evs = period_events(a.days)
    data = stats_data(evs, a.days)
    c = data["coverage"]
    low = a.min_gate_coverage is not None and c["sessions"] and c["gate_checked"] / c["sessions"] < a.min_gate_coverage
    if a.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        sys.exit(1 if low else 0)
    if not evs:
        print(f"no events in the last {a.days} days ({EVENTS} is written by gate, feature, lesson and the hooks)")
        return
    print_stats(data)
    if low:
        print(f"stats FAILED: the gate ran a command in {c['gate_checked']} of {c['sessions']} sessions "
              f"(less than {a.min_gate_coverage:.0%})")
        sys.exit(1)
