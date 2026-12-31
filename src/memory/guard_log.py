"""The `guard` command: which rules of the guard hook blocked a call, and which blocks were false alarms."""
import argparse
import datetime as dt
import json
import platform
import sys
from typing import Dict, List

from .base import EVENTS, EVENTS_OLD, PACK_VERSION, die, ensure
from .records import is_human
from .runlog import log_event, read_jsonl


# ---------------------------------------------------------------- guard blocks
# The names that the guard hook writes. A report shows any other name as `other`: a name can come from a project.
GUARD_RULES = ("pack-file", "pack-folder", "hidden-change", "git-hooks", "guard-error", "specification", "test-change", "test-change-append-only")
GUARD_VIA = ("shell", "file", "patch")
GUARD_VERDICTS = ("false-alarm", "correct")


def period_events(days: int) -> List[dict]:
    """The run log lines of the last `days` days, from the two files of the log."""
    since = (dt.datetime.now() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    return [e for p in (EVENTS_OLD, EVENTS) for e in read_jsonl(p) if str(e.get("ts", "")) >= since]


def guard_blocks(evs: List[dict]) -> List[dict]:
    """Each block with its id (the start of the hash of its line) and the last verdict of a person ("" for none)."""
    verdicts = {str(e.get("block")): e.get("verdict") for e in evs if e.get("ev") == "guard_mark"}
    out = []
    for e in evs:
        if e.get("ev") == "guard_block":
            bid = str(e.get("h") or "")[:10]
            verdict = verdicts.get(bid) if bid else ""
            out.append({"id": bid, "ts": str(e.get("ts", "")), "session": str(e.get("session") or ""),
                        "rule": e.get("rule") if e.get("rule") in GUARD_RULES else "other",
                        "via": e.get("via") if e.get("via") in GUARD_VIA else "other",
                        "verdict": verdict if verdict in GUARD_VERDICTS else ""})
    return out


def guard_data(evs: List[dict]) -> dict:
    blocks = guard_blocks(evs)
    rules: Dict[str, dict] = {}
    for b in blocks:
        r = rules.setdefault(b["rule"], {"blocks": 0, "false_alarm": 0, "correct": 0, "not_judged": 0, "via": {}})
        r["blocks"] += 1
        r[{"false-alarm": "false_alarm", "correct": "correct"}.get(b["verdict"], "not_judged")] += 1
        r["via"][b["via"]] = r["via"].get(b["via"], 0) + 1
    return {"blocks": len(blocks), "sessions": len({b["session"] for b in blocks if b["session"]}),
            "false_alarm": sum(r["false_alarm"] for r in rules.values()),
            "correct": sum(r["correct"] for r in rules.values()),
            "not_judged": sum(r["not_judged"] for r in rules.values()),
            "rules": dict(sorted(rules.items(), key=lambda kv: (-kv[1]["blocks"], kv[0])))}


def print_guard(g: dict) -> None:
    """The guard lines of `stats`."""
    if g["blocks"]:
        print(f"guard: {g['blocks']} blocked in {g['sessions']} sessions · judged by a person: {g['false_alarm']} false alarm, "
              f"{g['correct']} correct · {g['not_judged']} not judged")
        for name, r in g["rules"].items():
            print(f"  {r['blocks']}× {name}" + (f" ({r['false_alarm']} false alarm)" if r["false_alarm"] else ""))


def guard_report(evs: List[dict], days: int, stats: dict) -> dict:
    """What a person can send to the authors of the pack: counts only. No path, command, project, person or session id."""
    return {"pack": PACK_VERSION, "system": platform.system(), "python": ".".join(platform.python_version_tuple()[:2]),
            "days": days, "sessions": stats["sessions"], "guard": guard_data(evs),
            "gate": {k: stats["gate"][k] for k in ("runs", "failed", "skipped", "flaky")}, "stop_hook": stats["stop_hook"]}


def cmd_guard(a: argparse.Namespace) -> None:
    ensure()
    if a.action == "mark":
        guard_mark(a)
        return
    evs = period_events(a.days)
    if a.action == "report":
        from collections import Counter
        gates = [e for e in evs if e.get("ev") == "gate"]
        ran = [e for e in gates if e.get("result") in ("pass", "fail")]
        stops = Counter(e.get("outcome", "?") for e in evs if e.get("ev") == "stop")
        rep = guard_report(evs, a.days, {
            "sessions": len({e["session"] for e in evs if e.get("session")}),
            "gate": {"runs": len(ran), "failed": sum(1 for e in ran if e["result"] == "fail"), "skipped": len(gates) - len(ran),
                     "flaky": sum(1 for e in ran if e.get("flaky"))},
            "stop_hook": {"blocked": stops["blocked"] + stops["blocked-timeout"], "released_red": stops["released-red"]}})
        print(json.dumps(rep, indent=2) if a.json else guard_markdown(rep))
        return
    blocks = guard_blocks(evs)
    if a.json:
        print(json.dumps(blocks, indent=2))
        return
    if not blocks:
        print(f"the guard blocked nothing in the last {a.days} days, or it is not installed (`install.py project . --with-guard`)")
        return
    for b in blocks[-a.last:]:
        print(f"{b['id'] or '-':<10}  {b['ts']}  {b['rule']:<24} {b['via']:<6} {b['verdict'] or 'not judged'}")
    print("The log does not keep the command or the path. A person judges a block: memory.py guard mark --id <id> --as false-alarm|correct")


def guard_mark(a: argparse.Namespace) -> None:
    """A person judges a block. The agent that was blocked does not decide if the block was right."""
    if not a.id or not a.verdict:
        die("guard mark needs --id <id from `guard list`> and --as false-alarm|correct")
    if not is_human():
        die("a person judges a block, in a terminal. Ask the user to run: "
            f"memory.py guard mark --id {a.id} --as {a.verdict}")
    found = [b for b in guard_blocks(period_events(36500)) if b["id"] and b["id"] == a.id]
    if not found:
        die(f"no block with the id {a.id}; `memory.py guard list` shows them")
    log_event("guard_mark", block=a.id, verdict=a.verdict, rule=found[0]["rule"])
    if not any(b["id"] == a.id and b["verdict"] == a.verdict for b in guard_blocks(period_events(36500))):
        die("the run log did not take the line (AGENT_MEMORY_EVENTS=0 turns the log off)")
    print(f"{a.id} ({found[0]['rule']}): {a.verdict}")


def guard_markdown(rep: dict) -> str:
    g, gate, stop = rep["guard"], rep["gate"], rep["stop_hook"]
    out = ["### AI Quality Pack: use report", "",
           f"- Pack {rep['pack']}, {rep['system']}, Python {rep['python']}; last {rep['days']} days, {rep['sessions']} sessions",
           f"- Gate: {gate['runs']} runs, {gate['failed']} failed, {gate['skipped']} skipped, {gate['flaky']} flaky",
           f"- Stop hook: {stop['blocked']} blocked, {stop['released_red']} released without a passing gate",
           f"- Guard: {g['blocks']} blocked in {g['sessions']} sessions; a person judged {g['false_alarm'] + g['correct']}: "
           f"{g['false_alarm']} false alarm, {g['correct']} correct"]
    if g["rules"]:
        out += ["", "| Rule | Blocks | Shell / file / patch | False alarm | Correct | Not judged |", "|---|---|---|---|---|---|"]
        out += [f"| {n} | {r['blocks']} | {' / '.join(str(r['via'].get(v, 0)) for v in GUARD_VIA)} | {r['false_alarm']} | "
                f"{r['correct']} | {r['not_judged']} |" for n, r in g["rules"].items()]
    return "\n".join(out + ["", "Counts only: no path, command, project name, person or session id. Read it before you send it."])
