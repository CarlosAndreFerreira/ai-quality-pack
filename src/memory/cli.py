"""The command line: the parser and `main`."""
import argparse
import contextlib
import sys

from .base import enter_project_root
from .python_code import cmd_complexity
from .impact import cmd_impact
from .governance import cmd_audit, cmd_provenance, cmd_risk, cmd_secrets
from .gate import cmd_gate, cmd_gated_run
from .repro import cmd_counterexample, cmd_repro
from .mutants import cmd_mutants
from .verdict import CORE_COMMANDS, cmd_verdict
from .evaluator import cmd_evaluated
from .evidence import cmd_diff_view, cmd_evidence, run_as_json
from .pull_request import cmd_pr
from .triage import cmd_triage
from .factory import cmd_factory
from .doctor import cmd_doctor
from .session import cmd_compact, cmd_init, cmd_progress, cmd_start
from .feature_commands import cmd_feature
from .lesson_commands import cmd_lesson
from .task_commands import cmd_task
from .guard_log import GUARD_VERDICTS, cmd_guard
from .stats import cmd_event, cmd_stats


# ---------------------------------------------------------------- command line
def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # a pipe (hook, agent) gets UTF-8; a console never fails on a character
        with contextlib.suppress(Exception):
            stream.reconfigure(errors="replace") if stream.isatty() else stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(
        description="File-based agent memory: progress, features (+criteria), tasks, playbook lessons.",
        epilog="These are the core commands, enough for most work. `--help-all` lists each command: the others are for "
               "reports, pull requests, audits and unattended runs. Each command has its own `--help`.")
    p.add_argument("--help-all", action="store_true", help="show each command, not only the core commands")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create .agent-memory/").set_defaults(fn=cmd_init)

    s = sub.add_parser("start", help="session-start digest (use in a SessionStart hook)")
    for flag, d in (("--entries", 3), ("--features", 5), ("--lessons", 12), ("--commits", 5), ("--threshold", 2), ("--stale-hours", 24)):
        s.add_argument(flag, type=int, default=d)
    s.add_argument("--max-chars", type=int, default=6000, help="size limit of the digest (default 6000; 0 = no limit)")
    s.set_defaults(fn=cmd_start)

    s = sub.add_parser("progress", help="append a progress entry")
    s.add_argument("--done", required=True)
    s.add_argument("--next")
    s.add_argument("--blockers")
    s.add_argument("--task", help="task id this entry belongs to")
    s.set_defaults(fn=cmd_progress)

    s = sub.add_parser("compact", help="move old progress entries to progress-archive.md")
    s.add_argument("--keep", type=int, default=20)
    s.set_defaults(fn=cmd_compact)

    s = sub.add_parser("feature", help="features: add | pass | fail | vote | show | list | review | confirm | answer")
    s.add_argument("action", choices=["add", "pass", "fail", "vote", "show", "list", "review", "confirm", "answer"])
    s.add_argument("--question", action="append", default=[],
                   help="add: something that the requirement does not decide and that changes the result (repeatable). "
                        "A person answers it with `feature answer`")
    s.add_argument("--n", type=int, help="answer: the number of the question, as `feature review` shows it")
    s.add_argument("--by", dest="by", help="answer, confirm: the name of the person who decides. The sheet and the evidence show it")
    s.add_argument("--assumption", action="append", default=[],
                   help="add: something that the tests take as true and the requirement does not say (repeatable). "
                        "`feature review` shows these first to the person who confirms the tests")
    s.add_argument("--id")
    s.add_argument("--desc")
    s.add_argument("--criterion", action="append", help="testable acceptance criterion (repeatable)")
    s.add_argument("--test-file", action="append", default=[], metavar="FILE",
                   help="add: a test file of the criteria, written before the work (repeatable). `repro --test-file` with "
                        "the same file, not changed, then counts as a test written before the change")
    s.add_argument("--test-patch", action="append", default=[], metavar="FILE",
                   help="add: the same for a patch with the tests (for `repro --test-patch`)")
    s.add_argument("--evidence")
    s.add_argument("--verified-by", choices=["evaluator", "human", "ci", "self"])
    s.add_argument("--verdict", choices=["PASS", "FAIL", "UNKNOWN"])
    s.add_argument("--evaluator-id", help="label identifying an independent evaluator run")
    s.set_defaults(fn=cmd_feature)

    s = sub.add_parser("lesson", help="playbook: add | vote | list | candidates | status")
    s.add_argument("action", choices=["add", "vote", "list", "candidates", "status", "confirm"])
    s.add_argument("--by", choices=["agent", "human"], default="agent", help="who writes the lesson (default agent)")
    s.add_argument("--key")
    s.add_argument("--kind", choices=["mistake", "strategy"], default="mistake")
    s.add_argument("--rule", help="what to do next time (imperative, one sentence)")
    s.add_argument("--trigger", help="what happened")
    s.add_argument("--cause", help="root cause")
    s.add_argument("--skill", help="skill this lesson belongs to")
    s.add_argument("--vote", choices=["helpful", "harmful"])
    s.add_argument("--status")
    s.add_argument("--threshold", type=int, default=2)
    s.add_argument("--force", action="store_true", help="add even if a similar lesson exists")
    s.set_defaults(fn=cmd_lesson)

    s = sub.add_parser("task", help="work items: open | status | scope | note | link | show | list | worktree")
    s.add_argument("action", choices=["open", "status", "scope", "note", "link", "show", "list", "worktree"])
    s.add_argument("--id")
    s.add_argument("--title")
    s.add_argument("--source", help="where the request came from (issue #12, user chat, CI run…)")
    s.add_argument("--feature")
    s.add_argument("--scope", action="append", help="allowed file/dir glob for this task (repeatable)")
    s.add_argument("--status")
    s.add_argument("--note")
    s.add_argument("--link")
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_task)

    s = sub.add_parser("gate", help="run .agent-memory/gate.json commands; skipped if workspace unchanged since last pass")
    s.add_argument("--force", action="store_true")
    s.add_argument("--check", action="store_true", help="run nothing; exit 0 only if the gate passed for exactly this workspace")
    s.add_argument("--ref", help="git ref whose gate.json counts, and against which test changes are reported "
                                 "(default: AGENT_GATE_REF, else earliest active task base, origin default merge-base, or HEAD)")
    s.add_argument("--json", action="store_true", help="one JSON object in place of the text: result, record, exit code, output")
    s.set_defaults(fn=cmd_gate)
    s = sub.add_parser("gated-run", help="run an agent command, then the gate; a red gate goes back to the agent "
                                         "(for unattended runs, where hooks may not run)")
    s.add_argument("--agent-cmd", required=True, help="shell command that runs the agent; the task comes on stdin")
    s.add_argument("--retry-cmd", help="command for the rounds after a red gate (default: --agent-cmd), "
                                       "for example one that continues the same session")
    s.add_argument("--prompt", help="the task")
    s.add_argument("--prompt-file", help="file with the task")
    s.add_argument("--retries", type=int, default=2, help="agent rounds after a red gate (default 2)")
    s.add_argument("--timeout", type=int, default=3600, help="seconds for each agent round")
    s.set_defaults(fn=cmd_gated_run)
    s = sub.add_parser("repro", help="show a fix: a test that fails on the base commit and passes on the current code")
    s.add_argument("--test", help="shell command that runs the reproduction test")
    s.add_argument("--test-file", action="append", default=[], help="test file to copy onto the base (repeatable)")
    s.add_argument("--base", default="HEAD", help="commit without the fix (default HEAD: the fix is not committed)")
    s.add_argument("--expect", help="text that the failure on the base must print")
    s.add_argument("--test-patch", action="append", default=[], metavar="FILE",
                   help="patch with the test only, applied on the base (for a test inside a file that the fix changes)")
    s.add_argument("--base-env", action="append", default=[], metavar="NAME=VALUE",
                   help="variable for the run on the base only (for example a build directory of its own)")
    s.add_argument("--timeout", type=int, default=600)
    s.add_argument("--check", action="store_true", help="run nothing; exit 0 only if a reproduction was verified for this workspace")
    s.add_argument("--json", action="store_true", help="one JSON object in place of the text: result, record, exit code, output")
    s.set_defaults(fn=cmd_repro)
    s = sub.add_parser("counterexample", help="show a defect: a command that fails on the current code; the base says if the change changed this behaviour")
    s.add_argument("--test", help="shell command that fails when the defect is there")
    s.add_argument("--test-file", action="append", default=[], help="test file to copy onto the base (repeatable)")
    s.add_argument("--base", default="HEAD", help="commit without the change (default HEAD: the change is not committed)")
    s.add_argument("--id", help="the feature that the counterexample is for")
    s.add_argument("--expect", help="text that the failure on the current code must print")
    s.add_argument("--test-patch", action="append", default=[], metavar="FILE",
                   help="patch with the test only, applied on the base (for a test inside a file that the change touches)")
    s.add_argument("--base-env", action="append", default=[], metavar="NAME=VALUE",
                   help="variable for the run on the base only (for example a build directory of its own)")
    s.add_argument("--timeout", type=int, default=600)
    s.add_argument("--check", action="store_true", help="run nothing; exit 0 only if a counterexample was shown for this workspace")
    s.add_argument("--json", action="store_true", help="one JSON object in place of the text: result, record, exit code, output")
    s.set_defaults(fn=cmd_counterexample)
    s = sub.add_parser("evaluated", help="exit 0 when the evaluator passed a feature for exactly this code, 4 when not "
                                         "(the Stop hook asks this when gate.json has \"require_evaluator\": true; with "
                                         "\"regression\" in place of true, each complete verdict lets the stop pass)")
    s.add_argument("--if-required", action="store_true", help="exit 0 also when gate.json does not ask for the evaluator")
    s.add_argument("--is-required", action="store_true", help="only say if gate.json asks for the evaluator: exit 0 yes, 1 no")
    s.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                   help="wait for a complete verdict for this code, SECONDS at most (for an evaluator that runs in the background)")
    s.set_defaults(fn=cmd_evaluated)
    s = sub.add_parser("verdict", help="what the records support for this code: SUPPORTED or UNKNOWN (no text of an agent is read)")
    s.add_argument("--id", help="the feature that the verdict is for (for the run log)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_verdict)
    s = sub.add_parser("mutants", help="run the project's mutation tool (\"mutation_command\" in gate.json) on the changed lines")
    s.add_argument("--base", help="ref to compare with (default: the ref of the gate)")
    s.add_argument("--check", action="store_true", help="run nothing; exit 0 only if the tool passed for this workspace")
    s.set_defaults(fn=cmd_mutants)
    sub.add_parser("doctor", help="check that hooks, gate and memory can work in this repository").set_defaults(fn=cmd_doctor)
    s = sub.add_parser("evidence", help="Markdown block for a pull request: what was verified for this code, and what was not")
    s.add_argument("--base", default=None, help="ref to compare with (default: active task base, origin default merge-base, or HEAD)")
    s.add_argument("--cost-usd", type=float, help="cost of the agent run, if the caller knows it")
    s.add_argument("--strict", action="store_true", help="exit 1 when something is not verified or a warning exists")
    s.add_argument("--brief", action="store_true", help="compact 5 to 8 line PR Decision Brief instead of the full block")
    s.add_argument("--json", action="store_true", help="one JSON object: risk, verdict, records, what is not verified, and the Markdown")
    s.set_defaults(fn=cmd_evidence)
    s = sub.add_parser("pr", help="open a draft pull request with the evidence block, only after a green gate; it never merges")
    s.add_argument("--title", required=True)
    s.add_argument("--base", help="base ref (default: the remote's default branch, else origin/main)")
    s.add_argument("--issue", type=int, help="issue that the pull request closes; also used to find a duplicate")
    s.add_argument("--cost-usd", type=float, help="cost of the agent run, if the caller knows it")
    s.add_argument("--dry-run", action="store_true", help="run the checks and print the text; push nothing, open nothing")
    s.add_argument("--evidence-file", help="evidence block from a job that ran the gate already (a pipeline with separate "
                                           "rights): no gate and no project code runs here")
    s.set_defaults(fn=cmd_pr)
    s = sub.add_parser("triage", help="is the requirement ready for work? exit 4 and the questions for the issue when it is not")
    s.add_argument("--file", help="file with the issue text (default: stdin)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_triage)
    s = sub.add_parser("factory", help="numbers of the agent line: pull requests, merge rate, time to merge, cost, reverts")
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--branch-prefix", default="agent/", help="branches that the agent line opens (default agent/)")
    s.add_argument("--no-github", action="store_true", help="only the local run log")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_factory)
    s = sub.add_parser("risk", help="risk rules of the project (\"risk_rules\" in gate.json) against the change: check | waive")
    s.add_argument("action", nargs="?", default="check", choices=["check", "waive"])
    s.add_argument("--rule", help="waive: the name of the rule")
    s.add_argument("--reason", help="waive: why no more review is necessary for these lines")
    s.add_argument("--base", help="ref to compare with (default: the ref of the gate)")
    s.add_argument("--strict", action="store_true", help="check: exit 1 when a rule matches without a waiver")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_risk)
    s = sub.add_parser("secrets", help="lines of the change that look like a secret (the gate runs this check)")
    s.add_argument("--base", default="HEAD", help="ref to compare with (in a pull request: the base branch)")
    s.set_defaults(fn=cmd_secrets)
    s = sub.add_parser("provenance", help="commit trailer that marks agent work: print it, set it, or check the commits")
    s.add_argument("--set", help="trailer text, for example \"Assisted-by: AI coding agent\"")
    s.add_argument("--off", action="store_true")
    s.add_argument("--check", metavar="BASE", help="exit 1 if a commit since BASE has no trailer")
    s.set_defaults(fn=cmd_provenance)
    s = sub.add_parser("audit", help="the run log as an audit record, with a checksum; --out writes it for an archive")
    s.add_argument("--days", type=int, default=90)
    s.add_argument("--out", help="file to write (JSON lines)")
    s.add_argument("--verify", action="store_true", help="check the hash chain of the run log; exit 1 if a line was changed, removed or inserted")
    s.add_argument("--head", help="with --verify: the head hash that an earlier `audit` printed (finds a cut at the end)")
    s.set_defaults(fn=cmd_audit)
    s = sub.add_parser("complexity", help="Python functions that the change made more complex than a limit")
    s.add_argument("--base", default="HEAD")
    s.add_argument("--max", type=int, default=10)
    s.set_defaults(fn=cmd_complexity)
    s = sub.add_parser("impact", help="Python test files and modules statically affected by a change (AST imports)")
    s.add_argument("--base", default="HEAD", help="ref to compare with (default HEAD)")
    s.add_argument("--file", action="append", default=[], metavar="FILE",
                   help="inspect these Python file(s) directly instead of the git diff (repeatable)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_impact)
    s = sub.add_parser("diff-view", help="the change since a base, without the comments it added (for the evaluator)")
    s.add_argument("--base", default="HEAD")
    s.set_defaults(fn=cmd_diff_view)

    s = sub.add_parser("event", help="append one run-log event to events.jsonl (used by hooks)")
    s.add_argument("--ev", required=True)
    s.add_argument("--field", action="append", default=[], help="key=value (repeatable)")
    s.set_defaults(fn=cmd_event)
    s = sub.add_parser("guard", help="what the guard hook blocked: list the blocks, judge one, or a report without project data")
    s.add_argument("action", choices=["list", "mark", "report"], nargs="?", default="list")
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--last", type=int, default=20, help="list: show at most this number of blocks")
    s.add_argument("--id", help="mark: the id that `guard list` shows")
    s.add_argument("--as", dest="verdict", choices=GUARD_VERDICTS, help="mark: was the block right? A person decides")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_guard)
    s = sub.add_parser("stats", help="run statistics from events.jsonl: gate failures, evaluator rounds, stop-hook releases")
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--json", action="store_true")
    s.add_argument("--min-gate-coverage", type=float, metavar="RATE",
                   help="exit code 1 when the gate ran a command in a smaller part of the sessions (0 to 1)")
    s.set_defaults(fn=cmd_stats)
    if "--help-all" in sys.argv[1:]:
        p.print_help()
        sys.exit(0)
    # The default help lists the core commands only: an agent reads this text, and 26 commands cost context.
    # Each command still runs, and has its own --help.
    sub._choices_actions = [c for c in sub._choices_actions if c.dest in CORE_COMMANDS]
    sub.metavar = "{" + ",".join(c.dest for c in sub._choices_actions) + ",...}"
    a = p.parse_args()
    enter_project_root()
    if getattr(a, "json", False) and a.cmd in ("gate", "repro", "counterexample"):
        run_as_json(a)
    a.fn(a)


if __name__ == "__main__":
    main()
