"""The verdict of the evaluator: when the gate file asks for it, and what it needs."""
import argparse
import contextlib
import sys
import time
from typing import List

from .base import EVENTS, GATE, ensure
from .runlog import clean, log_event, read_jsonl
from .records import load_features
from .workspace import changed_repo_files, code_state_hash, gate_config, load_config, resolve_gate_ref
from .repro import counterexample_fresh, repro_fresh
from .verdict import repro_supports


# ---------------------------------------------------------------- verdict of the evaluator
EVALUATOR_STATES = {"NONE": "no verdict of the evaluator for this code", "FAIL": "the evaluator gave FAIL for this code",
                    "UNKNOWN": "the evaluator gave UNKNOWN for this code",
                    "PENDING": "the runs of the evaluator for this code are not complete"}
EVALUATOR_HELP = """The gate file asks for a verdict of the evaluator for the code that you leave ("require_evaluator": true).
1. Record the acceptance criteria as a feature, if no feature has them: `memory.py feature add`.
2. Start the `evaluator` subagent, in a separate context, with the requirement as the user wrote it and the feature id.
   It records its verdict. Do not record a verdict for your own work.
3. Wait for the verdict in this turn: do not stop while the evaluator runs. If the evaluator runs in the background,
   run `memory.py evaluated --wait 100` again and again, until it prints a PASS, a FAIL or an UNKNOWN.
4. A change of the code after the verdict needs a new verdict.
If the work cannot pass, do not say that it is done: say in your last message that the work is NOT done, and give the
failures that the evaluator found."""


EVALUATOR_HELP_REGRESSION = """The gate file asks for a run of the evaluator for the code that you leave ("require_evaluator": "regression").
1. Record the acceptance criteria as a feature, if no feature has them: `memory.py feature add`.
2. Start the `evaluator` subagent, in a separate context, with the requirement as the user wrote it and the feature id.
   It records its verdict. Do not record a verdict for your own work.
3. Wait for the verdict in this turn: do not stop while the evaluator runs. If the evaluator runs in the background,
   run `memory.py evaluated --wait 100` again and again, until it prints a PASS, a FAIL or an UNKNOWN.
4. A change of the code after the verdict needs a new verdict. After 2 evaluations in one session (`max_evaluations`
   in the gate file), a later change does not block the stop: do not start the evaluator again.
Only a missing verdict blocks the stop. A FAIL, an UNKNOWN or a `regression` counterexample does not block. Then decide
yourself if the work is done, and give in your last message what the evaluator found and what it did not verify.
A `regression` counterexample (a command that passes on the base and fails on your code) shows that the behaviour
changed: name the change in your last message. A person decides if the request wants it."""


def evaluator_mode() -> str:
    """What the gate file of the base ref asks of the evaluator: "" (nothing), "pass" (`"require_evaluator": true`:
    the stop needs a PASS) or "regression" (`"require_evaluator": "regression"`: the stop needs a verdict, of any
    result; a `regression` counterexample is reported and does not block). The gate reads the committed file, so an agent cannot turn the check off in
    its session. Measured on 40 hard issues with one model as the author and the evaluator (docs/RESULTS.md): neither
    mode made an answer "done" more reliable than that of the bare agent. With "pass" the agent said "not done" for most
    correct patches; with "regression" a `regression` counterexample was on 12 wrong and 9 correct patches. The modes
    stay for a measurement with other models; they are not a recommendation."""
    if not GATE.exists():
        return ""
    with contextlib.suppress(Exception):
        value = gate_config(resolve_gate_ref(None)[0])[0].get("require_evaluator")
        if isinstance(value, str) and value.strip().lower() == "regression":
            return "regression"
        return "pass" if value else ""
    return ""


def evaluator_required() -> bool:
    """The gate file of the base ref asks for the evaluator, in one of the two modes of `evaluator_mode`."""
    return bool(evaluator_mode())


MAX_EVALUATIONS = 2


def max_evaluations() -> int:
    """`"max_evaluations": N` in the gate file of the base ref (default 2, 0 for no limit). For the "regression"
    mode only: after N verdicts in one session, a change of the code without a verdict does not block the stop.
    Seen on 2026-11-24: one session had 4 runs of the evaluator, took 28 minutes and cost 6 times a usual session."""
    with contextlib.suppress(Exception):
        return max(0, int(gate_config(resolve_gate_ref(None)[0])[0].get("max_evaluations", MAX_EVALUATIONS)))
    return MAX_EVALUATIONS


def evaluations_in_session() -> int:
    """For how many states of the code this session has a verdict (a grade or a vote) or a counterexample in the run log."""
    events = read_jsonl(EVENTS)
    for i in range(len(events) - 1, -1, -1):
        if events[i].get("ev") == "session_start":
            events = events[i:]
            break
    # an evaluator that shows a counterexample and records no verdict did run also (2 of 3 sessions on 2026-11-24)
    return len({e.get("hash") for e in events if e.get("hash") and (
        (e.get("ev") == "feature" and e.get("result") in ("pass", "fail", "vote"))
        or (e.get("ev") == "counterexample" and e.get("result") == "shown"))})


def digest_evaluator() -> List[str]:
    """Session start: what the agent must do before it changes the code, when the stop needs the evaluator.
    From the measurement of 2026-11-23: the agent learned about the evaluator at the Stop hook, after the change,
    so no test was recorded with the criteria, and the records gave no PASS for 12 correct patches."""
    mode = evaluator_mode()
    if not mode:
        return []
    last = ("The stop needs a verdict of the evaluator, of any result. A `regression` counterexample does not block: "
            "name the change of behaviour in your last message."
            if mode == "regression" else "The stop needs a PASS of the evaluator for the code that you leave.")
    return ["## The stop needs the evaluator (`require_evaluator` in gate.json)",
            "- Before you change the code: write a test that fails now, and record it with the criteria: "
            "`memory.py feature add --id <F> --desc \"<what>\" --criterion \"<what must be true>\" --test-file <test file>`. "
            "A test that is not recorded with the criteria does not support a PASS.",
            "- After the change: start the `evaluator` subagent with the requirement and the feature id, and wait for "
            "its verdict (`memory.py evaluated --wait 100`).",
            f"- {last}", ""]


def evaluator_state(feats: List[dict]) -> tuple:
    """(state, feature ids): what the records say that the evaluator found for exactly this code. A grade or a vote
    for other code does not count. One FAIL decides; a PASS needs that no feature of this code is open.
    The pack cannot tell who wrote a record: with `verdict_evidence` (the default), a PASS also needs a reproduction
    that a command verified."""
    cur, states = code_state_hash(), {}
    for f in feats:
        vs = f.get("vote_summary") or {}
        if vs.get("hash") == cur and vs.get("status") in ("PASS", "FAIL", "UNKNOWN", "PENDING"):
            states[f["id"]] = vs["status"]
        elif f.get("graded_hash") == cur and not f.get("passes"):
            states[f["id"]] = "FAIL"
        elif f.get("graded_hash") == cur and f.get("verified_by") == "evaluator":
            states[f["id"]] = "PASS"
    for state in ("FAIL", "UNKNOWN", "PENDING", "PASS"):
        ids = sorted(i for i, s in states.items() if s == state)
        if ids:
            return state, ids
    return "NONE", []


def wait_for_verdict(seconds: int) -> tuple:
    """(state, feature ids) of the evaluator for this code. While no verdict is complete, look again each 3 seconds,
    for `seconds` at most."""
    end = time.monotonic() + max(0, seconds)
    state, ids = evaluator_state(load_features())
    while state in ("NONE", "PENDING") and time.monotonic() < end:
        time.sleep(min(3.0, max(0.1, end - time.monotonic())))
        state, ids = evaluator_state(load_features())
    return state, ids


def evaluated_regression(wait: int) -> None:
    """`memory.py evaluated` with `"require_evaluator": "regression"`. Returns when the stop can go on: a complete
    verdict, or the limit of evaluations of this session. Exit code 4 for no verdict.
    A `regression` counterexample does not block (it did before 2026-11-25): it shows that the behaviour changed. In
    the measurement of 2026-11-24 the reference fix failed the same command in 14 of 18 runs, and the agent that the
    block told to correct the code moved its patch back to the behaviour of the base in 16 of 18."""
    state, ids = evaluator_state(load_features())
    limit, done = max_evaluations(), evaluations_in_session()
    if state == "NONE" and limit and done >= limit:
        log_event("evaluated", result="LIMIT", required=True, mode="regression", evaluations=done)
        print(f"evaluator: no verdict for this code, and this session has {done} evaluations (the limit is {limit}): "
              "the stop is not blocked")
        print("Do not start the evaluator again. Say in your last message that the last change has no verdict of the evaluator.")
        return
    state, ids = wait_for_verdict(wait)
    cx = counterexample_fresh()  # the evaluator can record one while this command waits
    regression = bool(cx and cx.get("kind") == "regression")
    log_event("evaluated", result=state, id=",".join(ids) or None, required=True, waited=wait or None,
              mode="regression", regression=regression or None)
    if state not in ("NONE", "PENDING"):
        print(f"evaluator: {state} for this code ({', '.join(ids)}): the stop is not blocked")
        if regression:
            print(f"A check that passes on the base fails on this code: `{clean(cx.get('test', '?'), 160)}`. The behaviour "
                  "changed. Name this change in your last message: a person decides if the request wants it.")
        if state != "PASS":
            print("Give in your last message what the evaluator found and what it did not verify.")
        return
    print(f"evaluator: {EVALUATOR_STATES[state]}" + (f" ({', '.join(ids)})" if ids else ""))
    print(f"code: {code_state_hash()[:12]}")
    print(EVALUATOR_HELP_REGRESSION)
    sys.exit(4)


def cmd_evaluated(a: argparse.Namespace) -> None:
    """Did the evaluator pass a feature for exactly this code? Exit code: 0 yes, 4 no. `--if-required`: also 0 when
    the gate file does not ask for it. `--is-required`: 0 when the gate file asks for it, 1 when not (no other check).
    Also 0 when no file changed since the base of the comparison: a session that only answered a question has
    nothing for the evaluator to grade (seen on 2026-11-19: the Stop hook blocked such a session 3 times).
    `--wait SECONDS`: while no verdict is complete for this code, look again each 3 seconds, for SECONDS at most. An
    agent whose evaluator runs in the background waits with this command (seen on 2026-11-19: in 3 of 3 sessions the
    agent stopped before the verdict, and the Stop hook used its 3 blocks in 35 seconds).
    With `"require_evaluator": "regression"`: exit code 0 for each complete verdict (PASS, FAIL, UNKNOWN), and 4 for
    no verdict for this code."""
    ensure()
    mode = evaluator_mode()
    required = bool(mode)
    if a.is_required:
        print("evaluator: required" if required else "evaluator: not required")
        sys.exit(0 if required else 1)
    if a.if_required and not required:
        print("evaluator: not required")
        return
    if not changed_repo_files(resolve_gate_ref(None)[0]):
        log_event("evaluated", result="NOCHANGE", required=required)
        print("evaluator: no file changed since the base of the comparison, so no verdict is necessary")
        return
    if mode == "regression":
        evaluated_regression(a.wait or 0)
        return
    state, ids = wait_for_verdict(a.wait or 0)
    log_event("evaluated", result=state, id=",".join(ids) or None, required=required, waited=a.wait or None, mode=mode or None)
    if state == "PASS":
        print(f"evaluator: PASS for this code ({', '.join(ids)})")
        return
    print(f"evaluator: {EVALUATOR_STATES[state]}" + (f" ({', '.join(ids)})" if ids else ""))
    print(f"code: {code_state_hash()[:12]}")  # the Stop hook uses this text to know that nothing changed between two stops
    print(EVALUATOR_HELP)
    sys.exit(4)


def verdict_evidence_problem(verdict: str) -> str:
    """A verdict of the evaluator needs evidence that a command produced for this code. "" when the verdict has it.
    This is the default: the evaluator did not separate wrong patches from correct patches on hard issues, on two
    models (docs/RESULTS.md). A record of a command did not separate them either, but it is a fact that a person can
    check, and a text is not. `"verdict_evidence": false` in config.json turns it off."""
    if not load_config().get("verdict_evidence", True):
        return ""
    if verdict == "PASS" and repro_fresh() and not repro_supports():
        return ("verdict_evidence: the reproduction for this code used a test that was not recorded before the change. Such a "
                "test can agree with a wrong change, so it does not support a PASS. Record the tests with the criteria "
                "(`memory.py feature add --test-file`), before the work. A person accepts later tests with "
                '`"accept_later_tests": true` in config.json. Until then the result is UNKNOWN')
    if verdict == "PASS" and not repro_fresh():
        return ("verdict_evidence: a PASS needs a reproduction for this code (`memory.py repro --test ...`: a test that fails on "
                "the base and passes now). Without it, the result is UNKNOWN: use `feature vote --verdict UNKNOWN`, with the reason. "
                "`memory.py verdict` prints what the records support")
    if verdict == "FAIL" and not counterexample_fresh():
        return ("verdict_evidence: a FAIL needs a counterexample for this code (`memory.py counterexample --test ...`: a command "
                "that fails on the change). Without it, the result is UNKNOWN: use `feature vote --verdict UNKNOWN`, with the reason")
    return ""
