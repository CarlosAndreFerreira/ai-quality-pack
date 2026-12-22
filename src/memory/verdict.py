"""What the records of commands support for this code."""
import argparse
import contextlib
import json
import sys
from typing import List, Optional

from .base import GATE, ensure
from .runlog import clean, log_event
from .workspace import NEW_GATE_NOTE, gate_config, gate_fresh, load_config, resolve_gate_ref
from .repro import counterexample_fresh, repro_before_change, repro_confirmed, repro_fresh
from .mutants import mutants_state


# ---------------------------------------------------------------- verdict of the records
GATE_NOT_REVIEWED = "the gate file is new and not committed: no person reviewed its commands"


def gate_review_note() -> List[str]:
    """For the verdict: the same state, as a note. The result of the verdict does not change."""
    with contextlib.suppress(Exception):
        if GATE.exists() and NEW_GATE_NOTE in (gate_config(resolve_gate_ref(None)[0])[1] or ""):
            return [GATE_NOT_REVIEWED]
    return []


CORE_COMMANDS = ("init", "start", "task", "feature", "gate", "repro", "counterexample", "verdict", "evidence", "doctor")


def later_tests_accepted() -> bool:
    """`"accept_later_tests": true` in config.json: a reproduction with a test that was not recorded before the change
    counts as support. Off by default: in our measurement 2 of 3 such reproductions were on wrong patches."""
    return bool(load_config().get("accept_later_tests"))


def repro_supports() -> bool:
    """A verified reproduction for this code that counts: its test was recorded with the criteria, before the change,
    or a person accepts tests that were written later."""
    return repro_fresh() and (repro_before_change() or later_tests_accepted())


def unknown_fields(missing: list, gate, repro, counts, mut: Optional[str], cx: Optional[dict]) -> dict:
    """The type of an UNKNOWN, and what moves it: one step for each record that is missing or does not count.
    `no-evidence`: no command gave a record for this code. `weak-evidence`: a command ran, and its record does not count."""
    cx_kind = (cx or {}).get("kind")
    steps = []
    if not gate:
        steps.append("run `memory.py gate`")
    if not repro:
        steps.append('run `memory.py repro --test "<command>"` with a test that fails on the base')
    elif not counts:
        steps.append("record the tests with the criteria (`feature add --test-file`), before the work")
    if mut == "fail":
        steps.append("add a test that fails on the mutants that stayed alive, then run `memory.py mutants` again")
    if cx_kind == "base-not-seen":
        steps.append("the counterexample did not load the code of the base: make its check read the code of the "
                     "workspace (no absolute path), then run `memory.py counterexample` again")
    return {"unknown": "no-evidence" if missing else "weak-evidence", "next": steps}


def confirmation_record(before) -> tuple:
    """(value for the records, notes): did a person confirm the tests of the reproduction? It does not change the verdict."""
    if not before:
        return "none", []
    if repro_confirmed():
        return "by a person", []
    return "no", ["no person confirmed the tests (`feature review`, then `feature confirm`): a test from the requirement "
                  "alone can read it wrong"]


def records_verdict() -> dict:
    """What the records for exactly this code support. Commands wrote these records; no text of an agent is read.

    SUPPORTED: the gate passed and a reproduction is verified, and no check that passes on the base fails on this code.
    This is support and not proof: 2 of 3 verified reproductions were on wrong patches. UNKNOWN: the rest.
    A `regression` counterexample (a check that passes on the base fails on this code) gives UNKNOWN of the type
    `behaviour-changed`, not FAIL: it shows that the behaviour changed, and a person decides if the request wants that
    change. In the measurement of 2026-11-24 it was on 12 wrong patches and on 9 correct patches, and in 14 of 18 runs
    the reference fix of the maintainers failed the same command (docs/RESULTS.md). No record of the pack gives FAIL."""
    cx, gate, repro, mut = counterexample_fresh(), gate_fresh(), repro_fresh(), mutants_state()
    before = repro and repro_before_change()
    records = {"gate": "pass" if gate else ("none" if gate is None else "no pass"), "reproduction": "verified" if repro else "none",
               "reproduction_test": ("recorded before the change" if before else "not recorded before the change") if repro else "none",
               "counterexample": (cx or {}).get("kind") or "none", "mutation": mut or "not run"}
    records["tests_confirmed"], confirm_note = confirmation_record(before)
    if cx and cx.get("kind") == "regression":
        return {"verdict": "UNKNOWN", "records": records, "unknown": "behaviour-changed",
                "why": (f"a check that passes on the base fails on this code: `{clean(cx.get('test', '?'), 120)}`. The behaviour "
                        "changed. That is a defect only if the request does not want this change: the correct fix can change "
                        "the same behaviour"),
                "next": ["a person reads the request and decides if it wants this change of behaviour",
                         "if it does not, keep the old behaviour, then run the gate and `memory.py counterexample` again",
                         "if it does, the person grades the feature (`feature pass --verified-by human`): the records cannot "
                         "show that a changed behaviour is the wanted one"]}
    counts = repro and (before or later_tests_accepted())
    missing = [w for w, ok in (("a gate pass", bool(gate)), ("a verified reproduction", repro)) if not ok]
    notes = []
    if repro and not before:
        notes.append("the reproduction test was not recorded before the change: such a test can agree with a wrong change"
                     + ("" if counts else ". Record the tests with the criteria (`feature add --test-file`); "
                        'a person accepts later tests with `"accept_later_tests": true` in config.json'))
    notes += confirm_note
    if cx:
        notes.append(f"a check fails on this code ({cx.get('kind')}): alone, this type does not decide")
    if mut == "fail":
        notes.append("the mutation check did not pass")
    if missing or mut == "fail" or (repro and not counts):
        why = "; ".join((["no record of " + " and ".join(missing)] if missing else []) + notes)
        # two different cases, with different next steps: nothing was run for this code, or a command ran and
        # its record does not count. The first is work that is not done; the second is evidence that is weak
        return {"verdict": "UNKNOWN", "why": why, "records": records, **unknown_fields(missing, gate, repro, counts, mut, cx)}
    return {"verdict": "SUPPORTED", "records": records,
            "why": "; ".join(["the gate passed and a reproduction is verified for this code. This is support, not proof"] + notes + gate_review_note())}


def cmd_verdict(a: argparse.Namespace) -> None:
    """Print what the records support for this code. Exit code: 0 SUPPORTED, 3 UNKNOWN. No record gives FAIL (exit
    code 1) since version 0.10.3; the code is kept for a script that reads it."""
    ensure()
    v = records_verdict()
    log_event("verdict", result=v["verdict"], id=a.id, unknown=v.get("unknown"),
              **{k: val for k, val in v["records"].items()})
    if a.json:
        print(json.dumps(v, indent=2))
    else:
        print(f"verdict: {v['verdict']} ({v['why']})")
        print("records for this code: " + ", ".join(f"{k} {val}" for k, val in v["records"].items()))
        if v.get("unknown"):
            what = {"no-evidence": "no command gave a record for this code",
                    "behaviour-changed": "a check that passes on the base fails on this code"}.get(
                        v["unknown"], "a command ran, and its record does not count")
            print(f"unknown: {v['unknown']} ({what}). Next: " + "; ".join(v["next"]))
    sys.exit({"SUPPORTED": 0, "FAIL": 1}.get(v["verdict"], 3))
