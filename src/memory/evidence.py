"""The evidence block for a pull request, and the view of the change for the evaluator."""
import argparse
import contextlib
import json
import subprocess
import sys
from typing import List, Optional

from .base import DASH_COMMENT, EVENTS, GATE, HASH_COMMENT, REPRO, ROOT, SLASH_COMMENT, TASKS, die, ensure, git
from .runlog import clean, read_jsonl, safe_cmd
from .records import load_features, load_tasks
from .workspace import (
    NEW_GATE_NOTE, RISK_PATHS, change_size, code_state_hash, gate_config, gate_fresh, resolve_gate_ref,
    untracked_files, workspace_hash)
from .python_code import api_changes, evidence_api_lines
from .governance import risk_line, risk_matches
from .gate import (
    base_drift, current_gate_flaky, drift_line, evidence_flaky_lines, feature_coverage, impl_terms,
    out_of_scope_files, test_changes)
from .review import (
    RISK_FILES_MEDIUM, RISK_LINES_HIGH, RISK_LINES_MEDIUM, aggregate_feature_votes, decided_by, open_questions,
    required_evaluator_runs)
from .repro import _WHY, counterexample_fresh, repro_confirmed, repro_fresh
from .mutants import mutants_state
from .verdict import GATE_NOT_REVIEWED, records_verdict


# ---------------------------------------------------------------- evaluator view of the change
def is_comment_line(path: str, text: str) -> bool:
    """A whole-line comment in the language of `path`. Docstrings and code with a trailing comment stay."""
    ext, t = path.rsplit(".", 1)[-1].lower() if "." in path else "", text.strip()
    if ext in HASH_COMMENT:
        return t.startswith("#") and not t.startswith("#!")
    if ext in SLASH_COMMENT:
        return t.startswith(("//", "/*", "*/")) or (t.startswith("*") and not t.startswith("**"))
    if ext in DASH_COMMENT:
        return t.startswith("--")
    return False


def cmd_diff_view(a: argparse.Namespace) -> None:
    """The change since `--base`, without the comment lines that the change added.

    For the evaluator: a comment such as "thread-safe, the lock is held upstream" is a claim of the author.
    A reviewer that reads it tends to accept it. This view leaves only what the code does.
    """
    r = subprocess.run(["git", "diff", "--no-color", a.base, "--", ".", f":(exclude){ROOT.as_posix()}"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        die(f"git diff {a.base} failed: {clean(r.stderr.strip(), 200)}")
    out, cur, removed = [], "", 0
    for line in r.stdout.splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("+") and cur and is_comment_line(cur, line[1:]):
            removed += 1
            continue
        out.append(line)
    untracked = [f for f in untracked_files() if not f.startswith(ROOT.as_posix() + "/")]
    print("\n".join(out))
    for f in untracked[:50]:
        print(f"new file that git does not track (read it directly): {f}")
    print(f"[diff-view] base {a.base}; {removed} comment line(s) that the change added are not shown")


# ---------------------------------------------------------------- evidence for a pull request


def change_risk(ref: str, gaps: List[str], warnings: List[str], out_of_scope: Optional[List[str]] = None,
                rules: Optional[List[dict]] = None, drift: Optional[dict] = None) -> tuple:
    """(LOW|MEDIUM|HIGH, reasons). HIGH: where a wrong merge costs most. MEDIUM: large, out of scope, or a check has no record."""
    files, lines, paths = change_size(ref)
    high = [why for rx, why in RISK_PATHS if any(rx.search(p) for p in paths)]
    high += [f"risk rule `{m['name']}`: {m['why']}" for m in (risk_matches(ref)[0] if rules is None else rules) if not m["waived"]]
    if any(NEW_GATE_NOTE not in w for w in warnings):  # a new gate file is not a change of the gate: see evidence_gate_review
        high.append("tests or the gate file changed (see the warnings)")
    if any("gate did not pass" in g for g in gaps):
        high.append("the gate did not pass")
    if any("a recorded check fails on this code" in g for g in gaps):
        high.append("a counterexample was shown for this code")
    if lines > RISK_LINES_HIGH:
        high.append(f"{lines} changed lines (more than {RISK_LINES_HIGH})")
    if drift and drift.get("conflicts"):
        high.append(f"a merge with {drift['ref']} has conflicts")
    medium = []
    if lines > RISK_LINES_MEDIUM or files > RISK_FILES_MEDIUM:
        medium.append(f"{lines} changed lines in {files} files")
    if out_of_scope:
        medium.append(f"{len(out_of_scope)} file(s) changed outside the task scope")
    if gaps:
        medium.append(f"{len(gaps)} item(s) under \"Not verified\"")
    return ("HIGH", high) if high else ("MEDIUM", medium) if medium else ("LOW", ["small change, every check has a record"])


def evidence_gate(lines: List[str], gaps: List[str]) -> None:
    events = read_jsonl(EVENTS)
    last_gate = next((e for e in reversed(events) if e.get("ev") == "gate" and e.get("result") in ("pass", "fail")), None)
    fresh = gate_fresh()
    if fresh is None:
        lines.append("- Gate: this repository has no completion gate")
        gaps.append("no completion gate is configured")
    elif fresh:
        n = (last_gate or {}).get("commands")
        lines.append("- Gate: PASSED for exactly this code" + (f" ({n} commands)" if n else ""))
    else:
        failed = (last_gate or {}).get("failed") if (last_gate or {}).get("result") == "fail" else None
        lines.append("- Gate: NOT passed for this code" + (f" (last run failed: `{clean(failed, 100)}`)" if failed else ""))
        gaps.append("the completion gate did not pass for this code")


def evidence_checks(ref: str, lines: List[str], gaps: List[str]) -> None:
    """The records of the commands that show a result: reproduction, counterexample, mutation check."""
    if repro_fresh():
        rec = json.loads(REPRO.read_text(encoding="utf-8"))
        lines.append(f"- Reproduction: VERIFIED, `{clean(rec.get('test', '?'), 100)}` fails on {str(rec.get('base', '?'))[:12]} and passes on this code"
                     + (". The test was recorded with the criteria, before the change" if rec.get("recorded_test")
                        else ". The test was not recorded before the change: it can agree with a wrong change")
                     + ((". A person confirmed the test" if repro_confirmed() else ". No person confirmed the test")
                        if rec.get("recorded_test") else ""))
    else:
        lines.append("- Reproduction: none verified for this code")
        gaps.append("no test was shown to fail before the change and pass after it")
    counter = counterexample_fresh()
    if counter:
        what = {"regression": "it passes on the base: the behaviour changed, and a person decides if the request wants that",
                "not-fixed": "it fails on the base too: the change does not fix it",
                "base-not-seen": "the check did not load the code of the base"}.get(counter.get("kind"), "the base did not give a result")
        lines.append(f"- Counterexample: SHOWN, `{clean(counter.get('test', '?'), 100)}` fails on this code ({what})")
        gaps.append("a recorded check fails on this code (see Counterexample)")
    if GATE.exists():
        with contextlib.suppress(OSError, ValueError):
            if gate_config(ref)[0].get("mutation_command"):
                state = mutants_state()
                lines.append("- Mutation check: " + {"pass": "PASSED for this code (the tests caught each mutant of the changed lines)",
                                                     "fail": "FAILED for this code (a mutant lived, or the tool gave an error)"}.get(state, "not run for this code"))
                if state != "pass":
                    gaps.append("the mutation check did not pass for this code: the tests can accept a wrong version of the change")


def evidence_questions(feats: List[dict], lines: List[str], gaps: List[str]) -> None:
    """The questions about the requirement that no person answered: the change can be correct only by chance there."""
    asked = [(f["id"], len(open_questions(f))) for f in feats if open_questions(f)]
    if not asked:
        return
    lines.append("- Requirement: " + ", ".join(f"{n} question(s) of {fid} without an answer" for fid, n in asked[:8]))
    gaps.append("the requirement does not decide a part of the behaviour, and no person answered ("
                + ", ".join(f"`memory.py feature review --id {fid}`" for fid, _ in asked[:4]) + ")")


def features_of_the_change(feats: List[dict]) -> List[dict]:
    """The features that this change is about: the one whose recorded tests the verified reproduction used, and the
    ones with a task that is not closed. The decisions of a feature from a year ago are not for this reviewer."""
    used: set = set()
    with contextlib.suppress(OSError, ValueError):
        rec = json.loads(REPRO.read_text(encoding="utf-8"))
        if rec.get("hash") == workspace_hash():
            used = set(rec.get("tests") or [])
    tasks = load_tasks() if TASKS.exists() else {}
    active = {t.get("feature") for t in tasks.values() if t.get("status") not in ("done", "dropped") and t.get("feature")}
    first = [f for f in feats if used & set(f.get("recorded_tests") or [])]
    return first + [f for f in feats if f["id"] in active and f not in first]


def evidence_decisions(feats: List[dict]) -> List[str]:
    """The questions that the requirement did not answer, with the answer of a person: what a reviewer of the
    change needs first, and what the author had to write by hand in the pull request before."""
    out: List[str] = []
    for f in features_of_the_change(feats):
        for i, x in enumerate(f.get("questions") or [], 1):
            if x.get("answer") and len(out) < 8:
                out.append(f"- {f['id']}, question {i}: {clean(x.get('q', ''), 240)}\n  - Answer ({decided_by(x)}): {clean(x['answer'], 300)}")
    return (["", "### Decisions about the requirement"] + out) if out else []


def evidence_grades(ref: str, feats: List[dict], lines: List[str], gaps: List[str]) -> None:
    """Which features are graded as passing, by whom, and what weakens a grade."""
    req_runs = required_evaluator_runs(ref=ref)
    cur_code_hash = code_state_hash()
    graded = [f for f in feats if f.get("passes")]
    graded_labels = []
    for f in graded[:8]:
        vs = f.get("vote_summary") or {}
        ver = f.get("verified_by") or "?"
        if vs.get("status") == "PASS" and vs.get("required", 1) > 1:
            graded_labels.append(f"{f['id']} by {ver} ({vs['pass']}/{vs['required']} runs)")
        else:
            graded_labels.append(f"{f['id']} by {ver}")
    lines.append(f"- Acceptance criteria: {len(graded)} of {len(feats)} features graded as passing"
                 + (" (" + ", ".join(graded_labels) + ")" if graded_labels else ""))
    evidence_questions(feats, lines, gaps)
    open_ids = [f["id"] for f in feats if not f.get("passes")]
    if open_ids:
        gaps.append("features not graded as passing: " + ", ".join(open_ids[:8]))
    for f in feats:
        if f.get("passes"):
            continue
        agg = aggregate_feature_votes(f.get("votes", []), cur_code_hash, req_runs) if f.get("votes") else None
        vs = f.get("vote_summary") or {}
        if agg and agg["split"]:
            gaps.append(f"evaluator split on {f['id']} ({agg['pass']} PASS, {agg['fail']} FAIL of {req_runs} runs)")
        elif vs.get("split"):
            gaps.append(f"evaluator split on {f['id']} ({vs.get('pass', 0)} PASS, {vs.get('fail', 0)} FAIL of {vs.get('required', req_runs)} runs)")
    selfgraded = [f["id"] for f in graded if (f.get("verified_by") or "") not in ("evaluator", "human", "ci")]
    if selfgraded:
        gaps.append("graded without an independent verifier: " + ", ".join(selfgraded[:8]))
    for f in graded[:8]:
        n = sum(1 for c in f.get("criteria") or [] if impl_terms(str(c)))
        if n:
            gaps.append(f"{n} of {len(f['criteria'])} criteria of {f['id']} name code: its PASS shows that the code is "
                        "as described, not that the behaviour is correct")


def evidence_coverage(ref: str, feats: List[dict], lines: List[str], gaps: List[str]) -> None:
    """Which part of the change the graded features cover: a PASS of a feature is not a PASS of the change."""
    cov = feature_coverage(ref, feats)
    if cov and cov["pending"]:
        ids = ", ".join(cov["pending_features"][:6])
        gaps.append(f"{len(cov['pending'])} changed file(s) are in the scope of {ids}, not graded yet: they wait for that grade")
    if cov and not cov["scoped"] and cov["pending"]:
        lines.append(f"- Feature coverage: 0 of {cov['files']} changed file(s) are in the scope of a graded feature; "
                     f"{len(cov['pending'])} are in the scope of a feature that is not graded yet")
        if cov["outside"]:
            gaps.append(f"{len(cov['outside'])} changed file(s) are not linked to a feature (`task open --title T --feature F --scope GLOB`): "
                        + ", ".join(clean(p, 80) for p in cov["outside"][:10]))
    elif cov and not cov["scoped"]:
        lines.append(f"- Feature coverage: not recorded. No task of a graded feature has a scope, thus the {cov['files']} "
                     "changed file(s) are not linked to a feature that passed")
        gaps.append(f"the {cov['files']} changed file(s) are not linked to a graded feature (`task open --title T --feature F --scope GLOB`): "
                    "a PASS of a feature is not a PASS of the change")
    elif cov:
        out = cov["outside"]
        covered = cov["files"] - len(out) - len(cov["pending"])
        lines.append(f"- Feature coverage: {covered} of {cov['files']} changed file(s) are in the scope of a graded feature"
                     + (f"; {len(cov['pending'])} are in the scope of a feature that is not graded yet" if cov["pending"] else ""))
        if out:
            gaps.append(f"{len(out)} changed file(s) are outside the scope of each graded feature, with no criteria and no evaluator: "
                        + ", ".join(clean(p, 80) for p in out[:10]) + (" ..." if len(out) > 10 else ""))


def evidence_gate_review(warnings: List[str], lines: List[str], gaps: List[str]) -> None:
    """A gate file that is not committed is a state of the project, not a risk of this change: it is so in each
    first use, and an alarm that is always on is not read. It has a line of its own and an item under "Not verified";
    the risk line is about the change. The warning stays in the list that `--strict` and `pr` read."""
    if not any(NEW_GATE_NOTE in w for w in warnings):
        return
    lines.append(f"- Gate file: not reviewed. {GATE.as_posix()} is not committed, so no person reviewed the commands of the gate. "
                 "A person reviews and commits it")
    gaps.append(GATE_NOT_REVIEWED)


def evidence_wider_scope() -> List[str]:
    """One line for each glob that was added to the scope of an open task after `task open`, with its reason."""
    tasks = load_tasks() if TASKS.exists() else {}
    out = []
    for t in tasks.values():
        if t.get("status") in ("done", "dropped"):
            continue
        for x in (t.get("scope_added") or [])[:6]:
            out.append(f"- Scope: `{clean(x['glob'], 80)}` was added to {t['id']} after the task was opened: {clean(x['why'], 200)}")
    return out


def evidence_report(ref: str, cost: Optional[float] = None, extra_warnings: Optional[List[str]] = None) -> tuple:
    """(Markdown text, gaps, warnings, risk label) for exactly this code.

    It states what is not verified as plainly as what is: a reviewer decides faster with the gaps in view.
    Everything comes from records that the checks wrote; nothing here is the agent's own claim.
    """
    lines, gaps = ["## Verification evidence", ""], []
    evidence_gate(lines, gaps)
    evidence_checks(ref, lines, gaps)
    feats = load_features()
    if feats:
        evidence_grades(ref, feats, lines, gaps)
        evidence_coverage(ref, feats, lines, gaps)
    else:
        lines.append("- Acceptance criteria: none recorded")
        gaps.append("no acceptance criteria were recorded")
    warnings = list(extra_warnings or []) + test_changes(ref)
    if GATE.exists():
        note = gate_config(ref)[1]
        warnings = ([note] if note else []) + warnings
    evidence_gate_review(warnings, lines, gaps)
    for w in [w for w in warnings if NEW_GATE_NOTE not in w][:10]:
        lines.append(f"- Warning: {clean(w, 200)}")
    oos = out_of_scope_files(ref)
    if oos:
        lines.append(f"- Out of scope: {len(oos)} file(s) ({', '.join(clean(p, 80) for p in oos[:10])})")
    lines += evidence_wider_scope() + evidence_api_lines(ref) + evidence_flaky_lines()
    stat = git("diff", "--shortstat", ref, "--", ".", f":(exclude){ROOT.as_posix()}")
    new = [f for f in untracked_files() if not f.replace("\\", "/").startswith(ROOT.as_posix().rstrip("/") + "/")]
    lines.append(f"- Change against {ref}: {stat.strip() or 'no tracked changes'}"
                 + (f"; {len(new)} new file(s) that git does not track yet ({', '.join(clean(p, 80) for p in new[:6])}"
                    + (" ..." if len(new) > 6 else "") + ")" if new else ""))
    made = untracked_files(generated=True)
    if made:
        lines.append(f"- Generated files: {len(made)} file(s) that git does not track and does not ignore (`__pycache__`, `.pyc`). "
                     "They are not counted as changes. Put them in .gitignore")
    drift = base_drift()
    if drift and drift["behind"]:
        lines.append("- Base branch: " + drift_line(drift))
        gaps.append(f"the checks did not run on a merge with {drift['ref']} ({drift['behind']} commit(s) behind"
                    + (", with conflicts)" if drift["conflicts"] else ")"))
    elif drift:
        lines.append(f"- Base branch: up to date with {drift['ref']} (as of the last fetch)")
    rules = risk_matches(ref)[0]
    for m in rules:
        lines.append("- R" + risk_line(m)[1:])
    risk, reasons = change_risk(ref, gaps, warnings, out_of_scope=oos, rules=rules, drift=drift)
    lines.append(f"- Review risk: {risk} ({'; '.join(reasons)})")
    lines.append(f"- Cost: ${cost:.2f} (given by the caller)" if cost is not None else "- Cost: not recorded")
    lines += evidence_decisions(feats)
    lines += ["", "### Not verified"] + ([f"- {g}" for g in gaps] if gaps else ["- nothing: every check above has a record for this code"])
    return "\n".join(lines), gaps, warnings, risk


JSON_SCHEMA = 1  # of the `--json` output of gate, repro, counterexample and evidence. A new key is not a new number;
# a key that goes away or changes its meaning is


def run_as_json(a: argparse.Namespace) -> None:
    """`--json` for a command that prints text for a person: the command runs as it is, and one JSON object goes to
    stdout in place of the text. The result comes from the record that the command wrote in the run log, not from
    the text. The exit code does not change. A script or another agent reads this, not the lines of a terminal."""
    import io as _io
    name = a.cmd
    before = len(read_jsonl(EVENTS)) if EVENTS.exists() else 0
    buf, code = _io.StringIO(), 0
    try:
        with contextlib.redirect_stdout(buf):
            a.fn(a)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 2)
    events = read_jsonl(EVENTS)[before:] if EVENTS.exists() else []
    record = next((e for e in reversed(events) if e.get("ev") == name), None)
    keep = ("result", "kind", "failed", "commands", "seconds", "warnings", "test", "base", "recorded_test", "timed_out", "policy", "id")
    out = {"schema": JSON_SCHEMA, "command": name, "exit": code,
           "result": (record or {}).get("result") or ("ok" if code == 0 else "no-record"),
           "why": _WHY.get("text") or ((record or {}).get("failed") and f"failed: {record['failed']}") or None,
           "record": {k: record[k] for k in keep if record and record.get(k) is not None} or None,
           "output": buf.getvalue()[-6000:]}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    sys.exit(code)


def brief_gate_text(ref: str, state: str) -> str:
    """`pass (pytest -q, ruff check .)`: which commands passed. A reviewer reads the commands faster than "pass"."""
    if state != "pass" or not GATE.exists():
        return state
    try:
        cmds = [str(c) for c in gate_config(ref)[0].get("commands") or []]
    except Exception:
        return state
    if not cmds:
        return state
    shown = ", ".join(clean(safe_cmd(c), 40) for c in cmds[:3]) + (f", +{len(cmds) - 3}" if len(cmds) > 3 else "")
    return f"{state} ({shown})"


def brief_extra_flags(ref: str, warnings: List[str]) -> List[str]:
    flags = [clean(w, 100) for w in warnings if NEW_GATE_NOTE not in w]
    oos = out_of_scope_files(ref)
    if oos:
        flags.append(f"{len(oos)} out-of-scope file(s)")
    rules = risk_matches(ref)[0]
    if rules:
        flags.append(f"{len(rules)} risk rule(s) matched")
    api = api_changes(ref)
    if api:
        flags.append(f"{len(api)} public API change(s): {clean(api[0], 80)}")
    flaky = current_gate_flaky()
    if flaky:
        flags.append(f"flaky gate ({clean(flaky, 60)})")
    return flags


def evidence_brief(ref: str, gaps: List[str], warnings: List[str], risk: str) -> str:
    """Compact 5 to 8 line PR Decision Brief derived solely from verified records."""
    v = records_verdict()
    recs = v["records"]
    verdict_txt = f"{v['verdict']} ({v['unknown']})" if v.get("unknown") else v["verdict"]
    gate_txt = brief_gate_text(ref, recs.get("gate", "none"))
    lines = [
        "## PR Decision Brief",
        f"- Verdict: {verdict_txt} · Risk: {risk}",
        f"- Checks: gate={gate_txt} · repro={recs.get('reproduction', 'none')} · counterexample={recs.get('counterexample', 'none')}",
    ]
    if v.get("unknown") == "no-evidence" and recs.get("gate") == "pass" and not load_features():
        lines.append("- Meaning: the gate passed, and no record shows a fix or a defect. That is normal for a task of one "
                     "session, where a reproduction is optional. A green gate is not proof: read the diff.")
    flags = brief_extra_flags(ref, warnings)
    if flags:
        lines.append("- Red flags: " + "; ".join(flags[:4]))
    feats = load_features()
    decisions = [f"{f['id']}: {clean(q, 80)}" for f in feats for q in open_questions(f)]
    if len(decisions) < 3:
        decisions += [f"{f['id']} assumes: {clean(a, 80)}" for f in feats for a in (f.get("assumptions") or [])]
    if decisions:
        lines.append("- Decisions to check: " + "; ".join(decisions[:3]))
    stat = git("diff", "--shortstat", ref, "--", ".", f":(exclude){ROOT.as_posix()}").strip()
    lines.append(f"- Change against {ref}: {stat or 'no tracked changes'}")
    if gaps:
        lines.append(f"- Not verified ({len(gaps)}): " + "; ".join(clean(g, 80) for g in gaps[:3]) + (" ..." if len(gaps) > 3 else ""))
    return "\n".join(lines)


def cmd_evidence(a: argparse.Namespace) -> None:
    """What was verified for exactly this code, as Markdown for a pull request or a final report."""
    ensure()
    ref, _, ref_warnings = resolve_gate_ref(a.base)
    text, gaps, warnings, risk = evidence_report(ref, a.cost_usd, ref_warnings)
    if getattr(a, "brief", False):
        text = evidence_brief(ref, gaps, warnings, risk)
    if getattr(a, "json", False):
        v = records_verdict()
        print(json.dumps({"schema": JSON_SCHEMA, "command": "evidence", "exit": 1 if a.strict and (gaps or warnings) else 0,
                          "ref": ref, "risk": risk, "verdict": v["verdict"], "records": v["records"],
                          "not_verified": gaps, "warnings": warnings, "markdown": text}, indent=2, ensure_ascii=False))
        sys.exit(1 if a.strict and (gaps or warnings) else 0)
    print(text)
    if a.strict and (gaps or warnings):
        sys.exit(1)
