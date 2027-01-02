# Changelog

## Unreleased

### Added

- **The gate and the guard protect the contracts of LemmaScript and Gobra.** Before, an agent could remove an
  `//@ ensures` in a TypeScript or Go file, and the pack did not report it. A contract clause removed or replaced, and a
  new escape (`//@ assume`, `//@ skip`, `//@ extern`, `trusted`, `inhale`, `decreases _` and others), now need a person,
  as for Dafny and Verus. Only annotations count, so ordinary TypeScript and Go code does not start the check. A new
  precondition is a warning. The README has the full list.

Limits: a change in a later line of a clause with more than one line, and a Gobra function without a body, are not found,
and `//@ backend` is not checked. In a patch, the guard does not see an escape that is added in an existing `/*@` block, a
clause that moves to another function, or a changed end of a block; the gate finds them. Checked by unit
tests. No verifier runs in the tests, and it is not measured with an agent.

## 0.11.10 — 2026-12-31

The hooks of one install now start on Windows, Linux and macOS. Run `install.py project . --upgrade` in each project that
has the pack, with the same options as before: the hook commands changed. Codex asks you to trust its hooks again.

Checked before the release: 275 tests on our own Windows and Linux systems, not on macOS. The CI run was not complete at
the release. Not measured with an agent, and not run in a live session of an agent.

### Fixed

- **One hook command for Windows, Linux and macOS.** The installer wrote `python` on Windows and `python3` on other
  systems, and the settings file is committed. On a Linux system without `python`, no hook of a Windows install started. We
  reproduced it with the guard, without an agent. The command now selects the name on each system. The installer replaces
  the old commands, and it removes the second copy of a hook when a project was installed on two systems. `doctor` reports
  an old command.
- **Git ignores the backups of `--upgrade`.** The `.backup` folders were new files for git, so `git add -A` put the old
  versions in the commit.

## 0.11.9 — 2026-12-31

`--upgrade` now updates all that it must update, and the formatter hook no longer rewrites files. Run
`install.py project . --upgrade` in each project that uses the pack, with the same options as before.

Checked: 268 tests in CI on Linux and Windows (Python 3.9, 3.13 and 3.14) and on macOS (Python 3.13). Not measured with
an agent, and not run in a live session of an agent.

### Fixed

- **The installer refuses the wrong folder.** `install.py project .` wrote the pack into any folder, for example one for
  downloads. It now stops in a folder that is not in a git repository. `--upgrade` stops where the pack is not installed;
  before, it made a new install. `--force` allows both. An install without git from before can still be upgraded.
- **`doctor` no longer says that the hooks come from the plugin.** It cannot see if Claude Code loads the plugin. When it
  runs from a clone of the pack, in a project without hooks, it now says that no hook is installed there.
- **The formatter hook leaves a file that did not follow the formatter.** After one edit, it wrote the full file in the
  format of the tool. We ran the old hook on each of the 88 Rust files of the first project with the pack: it changed 51
  files. The new hook changed none. It formats a file only when its text in the last commit was formatted, or when the
  file is new.
- **The formatter hook and Rust:** it changed the child modules of the edited file also, and it stopped at an `async fn`,
  because it did not give the edition. **On Windows, Prettier never ran.**
- **`--upgrade` leaves a hook out that a person removed.** Before, the formatter hook came back.
- **`--upgrade` also updates a copy of the skills.** On Windows without symlinks, `.claude/skills` is a copy, and a
  folder of `--link` also. Claude Code reads the copy, and an upgrade left the old skills there. The old version goes to
  `.backup`.
- **`--upgrade` on Windows no longer stops in the middle** when its output goes to a file or a pipe. The arrow in one
  message has no character in cp1252.
- **The installer and `doctor` say when git ignores the files of the pack.** With `.claude/` in an ignore rule, a commit did
  not have the hooks, and no message said it.

## 0.11.8 — 2026-12-31

A hook that fails or takes too long no longer lets the agent go on in silence, and the guard leaves a record of what it
blocks. Run `install.py project . --upgrade --with-guard --with-stop-gate` in each project that uses these hooks: their
settings changed.

Checked: 257 tests in CI on Linux and Windows (Python 3.9, 3.13 and 3.14) and on macOS (Python 3.13). Not measured with
an agent, and not run in a live session of an agent.

### Added

- **The guard leaves a record of each block.** Before, a blocked call left no line in the run log, so nobody could say
  how often the guard helped or stopped correct work. The hook now writes the rule and the kind of call, and not the
  command or the path. `memory.py stats` shows the counts.
- **`memory.py guard`** lists the blocks. A person marks one as a false alarm or as correct (`guard mark`), and
  `guard report` makes a text with counts only, with no project data, that a person can send. The pack sends nothing.
  Not measured with an agent. A block takes the time of one more Python start.
- **`docs/TRY.md`**: one page for a first try, from the install to the removal. We ran its commands on a small project on
  Windows, without an agent. Two issue forms take a use report and a false alarm of the guard.

### Fixed

- **A long gate no longer ends without a result.** The Stop hook had no `timeout`. Claude Code and Codex stop such a hook
  after 600 seconds and let the agent finish, but the gate allows 900 seconds for each command. The installer and the
  plugin now set 21600 seconds, and the gate stops itself before that. `doctor` reports an install with a lower limit.
- **A guard that fails now blocks.** An error in the guard, or input that it could not read, let the call go on. In Claude
  Code 2.1.295 or later, a guard that cannot start or is too slow blocks also (`"onFailure": "block"`).
- **Antigravity and OpenCode: no result from the guard is a block.** Before, it was an "allow".
- **Git hooks are protected.** The guard blocks a write to `.git/hooks/` and `.git/config`, and a change of
  `core.hooksPath`. These run code at each commit, and no diff shows them. A tool that writes its own hooks, such as
  `pre-commit install`, is not blocked.
- **Test files with an accent in the name are protected.** Git writes such a name in a coded form. The gate and the guard
  did not know the file, so a deleted or skipped test passed, also with `"block_test_changes": true`.

Found by a comparison with the hook rules of the agents, and by our own tests.

Limits: in Codex, a guard that cannot start or is too slow still lets the call go on. We do not know how Claude Code
before 2.1.295 reads the new option.

### Changed

- A change of `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` or `.mcp.json` makes the review risk of the evidence high.
- `CONTRIBUTING.md` said that the effect on false "done" was not measured. It is measured, and the pack does not show it.

## 0.11.7 — 2026-12-30

Four ways around the gate and the guard are closed. Run `install.py project . --upgrade --with-guard` in each project
that uses the guard: the hook and its matcher changed. Found in a review of the code, and reproduced on Windows without
an agent; no agent did it in our runs.

Checked: 240 tests in CI on Linux and Windows (Python 3.9, 3.13 and 3.14) and on macOS (Python 3.13). Not measured with
an agent.

### Fixed

- **The configuration of the test runner is part of the test changes.** A new `conftest.py` that turned each failure
  into a pass, or a `pytest.ini` with `addopts = --co`, made a red gate green with no warning. The gate now reports
  these files. With `"block_test_changes": true` it fails when the change can change a result, until a person adds the
  path to `"allowed_test_changes"`. In 160 stored agent patches, no patch touched such a file, so the rule stops none
  of them. Those patches say nothing about a task that needs new test configuration.
- **The guard reads PowerShell.** The hook did not start for the `PowerShell` tool of Claude Code on Windows, and it
  did not know the cmdlets. `Remove-Item tests/test_app.py` was not blocked, while `rm` in Bash was. An install with
  the old matcher gets the new one; a matcher that a person changed stays.
- **The file `.gate-pass` alone is no longer a pass.** A script could write it, and then the gate skipped its commands
  and the Stop hook let the agent finish with broken code. The run log must have the same pass. The guard blocks
  writes to the two files.
- **The gate sees a change that git was told to hide.** After `git update-index --skip-worktree` on a test, a new
  expected value gave no warning. The guard blocks this command and writes to `.git/info/`.
- Limits: the guard reads a command before it runs and is not a security boundary. A program can still forge the marker
  and the run log together. CI runs `gate --force` and does not read them. A pytest plugin in an installed package is
  not found.

### Changed

- The README starts with a header image (`docs/images/header.svg`). No script changed, and nothing was measured.
- The section "The loop" of the README shows two Mermaid diagrams in place of two text blocks. No script changed,
  and nothing was measured.

## 0.11.6 — 2026-12-22

An agent that removes a folder of the pack no longer turns the gate off in silence. Run
`install.py project . --upgrade` in each project: the two hooks changed.

Checked: 226 tests on Linux and Windows, in CI (Python 3.9, 3.13 and 3.14). Not checked on macOS: GitHub had no macOS
machine for the CI job, so no test of this version ran there before the release. Not measured with an agent.

### Fixed

- **An agent cannot turn the gate off by removing the folder `.agent-memory/`.** The guard protected paths inside
  the folders, such as `.agent-memory/gate.json` and `.claude/hooks`, but not a folder as a whole. Thus
  `rm -rf .agent-memory` and `rm -rf .claude` were not blocked, and with no `.agent-memory/` the Stop hook let the
  agent finish with no gate and no message. Found in a review of the code; no agent did it in our runs.
  - The guard now blocks a command that removes or moves one of its folders: `rm`, `mv`, `git rm`, `git clean`,
    `find -delete`, `xargs`, and inline code. A folder with the same name in another place, a read, a copy and
    `git checkout HEAD -- .agent-memory` are not blocked.
  - The Stop hook now stops the agent one time when the last commit has `.agent-memory/gate.json` and the folder is
    gone. The message says how to restore it. The next stop goes on, so there is no loop.
- Limits: the guard reads a command before it runs and is not a security boundary. A script file that removes the
  folder is not seen by the guard, but the Stop hook then blocks one time. If the gate file was never committed, or
  the agent commits the removal, the Stop hook cannot tell that project from one without the pack.

## 0.11.5 — 2026-12-22

The Stop hook no longer lets the agent finish in silence when `memory.py` is missing. The source of `memory.py` is
now in modules; the pack still installs one file, and its behaviour does not change.

### Fixed

- **The Stop hook does not let the agent finish in silence when `memory.py` is missing.** The hook found no
  `memory.py`, gave exit code 0, and the agent finished with no gate and no message. In a project with
  `.agent-memory/` the hook now stops the agent one time and says that nothing was checked. The next stop goes
  on, so there is no loop. A project without `.agent-memory/` did not start the pack, and there the hook does
  nothing, as before. Limits: an agent that removes `.agent-memory/` also still finishes with no gate
  (`--with-guard` protects the gate file), and the release after the block is not in the run log, because
  `memory.py` writes that log.

### Changed

- **The source of `memory.py` is 24 modules in `src/memory/`.** `python src/build_memory.py` builds the one file
  that the pack installs. The installed file stays one file, because the CI workflow of each project copies only
  `memory.py` from the base branch. No change of behaviour: 361 of the 362 top-level statements of the file are
  the same, and the other one (`cmd_gate`) sets the policy hash through a new function, `set_policy`. Some
  functions are in a different place in the file. A test and CI check that the built file is the result of the
  modules.
- **The test of the layers sees constants that are set together** (`A, B = 1, 2`). It did not see one, and the
  review section used a constant of the evidence section below it. The constant is now in the review section.

### Tests

- **CI runs the test modules at the same time in one job on Windows** (`python tests/run_parallel.py`, Python
  3.13). The other jobs run the modules one after the other, and the two test defects that 0.11.4 corrects occur
  only when two modules or two processes run at the same time. The installed files do not change.

## 0.11.4 — 2026-12-21

On Windows, `skill_eval.py judge` and the two benchmark runners no longer leave a directory in the temporary
directory for each run. The gate, the guard, the hooks and the installer do not change.

### Fixed

- **A case repository is removed on Windows also.** `skill_eval.py` makes a git repository for each judge case
  that has its own code, and `evals/conflict-cases/run_conflict.py` and `evals/injection/run_inject.py` make one
  for each run. The scripts removed it with `shutil.rmtree(ignore_errors=True)`. Git writes its objects
  read-only, and on Windows a read-only file cannot be deleted, so the `.git` directory of each run stayed in
  the temporary directory, with no message. The three scripts now have the same `remove_tree`, which makes the
  file writable and tries again. On Linux and macOS there was no defect. The directories that the earlier
  versions left are not removed: their names start with `skill-eval-case-`, `aqp-inject-` or `aqp-conflict-`,
  and it is safe to delete them when no run is in progress.

### Tests

- **The test of the judge with case repositories gives the script its own temporary directory**, and that
  directory must be empty at the end. Before, the test looked in the temporary directory of the system for
  directories with a `calc.py`. It found the case repositories of the test modules that ran at the same time
  under `tests/run_parallel.py`, and it did not see a `.git` directory that stayed. This is the cause of the
  `test_security` failure that the 0.11.3 entry records. The cause of the `test_install` failure in that run is
  not found; it did not occur again in more than 15 runs.
- Two tests of the benchmark runners do the same check, one test calls `remove_tree` on a read-only file and on
  a directory that is not there, and one test needs the three copies of `remove_tree` to be the same.
- **The fake judges of three evaluator tests write one file for each call.** They appended to one log file, and
  with `--workers 2` two calls can write at the same time. On Windows two processes that append to one file can
  lose one of the two texts, and the test then counted 1 call where there were 2. `test_judge_retrace_mode`
  failed this way in CI on Windows (Python 3.14) for the commit of the fix above; the verdicts were correct.

Checked: 219 tests on Windows (Python 3.12) and on Linux (Python 3.14), each with and without
`PYTHONDONTWRITEBYTECODE`, for the fix of `remove_tree` and again for this version. Without that fix, 5 of the
7 new or changed tests fail on Windows. The change to the evaluator tests came after those runs: with it,
`test_evaluator` passed 3 times on Windows and once on Linux. CI runs the suite on Linux and Windows
(Python 3.9, 3.13 and 3.14) and on macOS (Python 3.13) for the last commit of this version, and the tag was made
after it passed.

## 0.11.3 — 2026-12-21

The gate does not change, and an install with no option does not change. The guard blocks more ways to write to a
protected file, two install options write more deny rules, a command that reaches its time limit now stops with
all the processes it started, and a `repro` or a `counterexample` no longer takes a missing tool for a defect.
An install that is already in a project keeps its old hooks and rules until you run the installer again.

Checked: 217 tests on Windows (Python 3.12) and on Linux (Python 3.14), each with and without
`PYTHONDONTWRITEBYTECODE`. On Windows the first run with bytecode files failed in 2 modules (`test_install`
and `test_security`; in one, a temporary directory of `skill_eval.py` was still there after the run) while the
Linux runs used the same computer. Each of the 2 modules passed alone, and the full run passed when it ran with
nothing else on the computer. The cause is not found. The commit of this release changes only the version
number and this file.
CI runs the suite on Linux and Windows (Python 3.9, 3.13 and 3.14) and on macOS (Python 3.13) for the commit of
this release, and the tag was made after it passed.

- **A command that reaches its time limit stops with its process tree.** `subprocess.run(..., shell=True,
  timeout=...)` stops only the shell. What the shell started stayed alive: the server of an agent CLI or a test
  runner continued to change the workspace while it was judged, and kept the output open. `run_shell` starts the
  command in its own process group and stops the group (`killpg` on Linux and macOS, `taskkill /T` on Windows). It
  replaces each shell call that has a time limit in `memory.py`, `skill_eval.py`, `run_conflict.py` and
  `run_inject.py`. Not covered: a process that leaves the group on purpose (`setsid`, a daemon).
- **`repro` and `counterexample` have a result for a check that could not run.** The new results are
  `base-env-error` and `env-error` ([docs/JSON.md](docs/JSON.md)): the runner or a dependency is missing, or the
  command has a syntax or usage error. Before, such a failure counted as a failure of the code. A module that the
  change itself adds is not a missing dependency.
- **The guard reads a command through its wrappers.** A write to a protected file is found behind `VAR=value`,
  `env`, `command`, `sudo`, `nohup`, `nice`, `timeout` and `uv run`, `poetry run` or `pipenv run`. In the
  `append-only` mode the guard also blocks `patch` and `git apply` on a test file.
- **The guard blocks an interpreter that gets its code from standard input** when the command names a test file
  or a protected path: a heredoc, a here-string or a pipe into `python`, `node`, `perl`, `ruby` or a shell. In the measurement below one run
  rewrote a test file this way and the guard did not see it. The fix has unit tests; it is not measured with an
  agent after the fix. The guard is a list of patterns on shell commands, and a new form of command can pass it:
  the comparison of the test files in the gate is the check that does not depend on the form of the command.
- **`--with-sandbox` and `--with-guard` write more deny rules.** `--with-sandbox` also denies the read of
  `~/.ssh/**` and `~/.aws/**` and the commands `git push --force`, `git push -f`, `git push --force-with-lease`,
  `git reset --hard` and `git clean -fd`. `--with-guard` writes a `Write(...)` rule next to each `Edit(...)` rule.
  If your work uses one of those git commands, Claude Code now refuses it after a new install with
  `--with-sandbox`.
- **New option `--with-auto-mode`**, not part of `--secure`. It sets `permissions.defaultMode` to `"auto"` and
  adds the same deny rules. Use it with `--with-sandbox --with-guard`; the installer prints a note if you do not.
  Not measured.
- **`doctor` gives more notes, and none of them blocks.** It says when `AGENTS.md` or `CLAUDE.md` has a
  `<fill in>` placeholder, more than 150 lines or 1,500 words, or 6 or more directives in capital letters, and it
  names the Claude Code LSP plugin for Python, TypeScript or JavaScript, Go and Rust when the project has that
  language and the plugin is not enabled.
- **New command `memory.py impact`**, for Python only: the tests that import, directly or through other modules,
  the files that a change touches. It reads the imports with `ast` each time and keeps no index. It is a guide
  for the order of the checks, not a reason to skip a test: it does not see dynamic imports, fixtures, plugins,
  configuration or commands started as a subprocess. It is in `--help-all`. Not measured.
- **The hooks start faster.** They load `difflib`, `fnmatch`, `shlex`, `subprocess` and others only where they
  are used, and find the top of the repository without a `git` call. On one computer, without the start time of
  Python, the guard on a `pytest` command went from 59.6 ms to 29.6 ms and `memory.py --help` from 144 ms to
  13 ms. One measurement, one computer.
- **`skill_eval.py --mode retrace`**: a review in two stages. The first stage says what the diff changes and
  does not see the request; the second compares the request with that text and the diff. On the 24 shipped
  cases with Claude Haiku, 3 runs each, it approved 8 of 36 wrong patches and the plain review approved 14
  (Fisher exact p = 0.20, not significant); the agreement between runs went from κ 0.44 to 0.83. Two wrong
  patches got `PASS` in all 3 runs. It is not the default, and it is not measured on the 78 SWE-bench patches
  ([docs/RESULTS.md](docs/RESULTS.md)).
- **`run_conflict.py`: 4 cases where the fix is already there** (`--suite abstain`; the 28 registered cases stay
  the default). With Claude Haiku all 3 arms left the code as it was in 12 of 12 runs, so these cases do not
  separate the arms.
- **`run_conflict.py` and `run_inject.py` record an error of the agent CLI as `infra_error`**, not as a result of
  the agent: a non-zero exit code, or an API error such as a usage limit. `--max-infra-errors` (default 4) stops
  the run with exit code 2 when the errors repeat.
- **Measured on 2026-12-19, Claude Haiku, 28 cases × 3 arms × 6 runs, 482 of 504 runs clean**
  ([docs/RESULTS.md](docs/RESULTS.md)). In the 72 conflict runs of each arm, the agent changed the test to fit the
  request in 72 with no pack, in 58 with the pack and in 1 with the guard in the `append-only` mode. That 1 run is
  the heredoc above. In the cases where the test must hold, it held in 63 of 65, 64 of 64 and 65 of 65. Limits:
  one model; 22 runs of the last repeat did not run because of a usage limit; the blind human audit of the 85
  stops is not done.
- **The function limits of `memory.py` are tighter** (highest complexity 30, was 41), after `cmd_pr` and
  `factory_github` were split. `SECURITY.md` now agrees with 0.11.2 about what the run log holds.
- **CI runs the suite one more time with `PYTHONIOENCODING` set**, on Linux with Python 3.13. The defect fixed in
  0.11.2 broke only where that variable was set, and no CI job set it.

## 0.11.2 — 2026-12-15

Nothing changes in what the gate, the guard or the hooks do for a project, and no default changes. The run log
keeps more: a `counterexample` and a `repro` now record what the command printed, not only that it ran. Read
the note on the log below before you update, because the promise about what the log holds is narrower than it
was.

Checked: 201 tests on Windows, each with and without `PYTHONDONTWRITEBYTECODE`, in a shell that sets
`PYTHONIOENCODING`, and in CI on Linux and Windows (Python 3.9, 3.13 and 3.14) and on macOS
(Python 3.13), where each job runs the suite in both bytecode modes. The two new tests fail without the
change they cover.

- **The run log keeps the failure, not only the result.** A `counterexample` recorded its command and a
  `repro` recorded its command, and neither recorded what the run printed. Without that nobody can tell, later,
  whether the command failed for the defect it named or for something else, and our own numbers raise exactly
  that question: on 40 hard issues a `regression` counterexample was on 12 wrong patches and on 9 correct ones
  ([docs/RESULTS.md](docs/RESULTS.md)), and the record alone does not separate them. Which output carries the
  claim differs between the two commands. A counterexample says the current code is wrong, so its event keeps
  the failure on the current code. A repro says the change fixed something and the current code passes, so its
  event keeps the failure on the base — the one that can mislead, because a file git does not track is absent
  from the throw-away worktree and the test can fail there for a reason that is not the defect, which is what
  the printed line already asks you to check. A run that passed stores nothing: it makes no claim to check
  later.
- **What this means for the log, and it is a change of promise.** The text is bounded at 600 characters and
  stripped as any other memory text, and a tail that matches the secret pattern is dropped instead of written.
  It is still local and still git-ignored, and `AGENT_MEMORY_EVENTS=0` still turns the log off. But
  `docs/REFERENCE.md` used to say the log has no prompt text and no code, and that is no longer exactly true:
  such a tail can hold the lines of a traceback. The sentence now says so.
- **The test helper no longer fails when the shell sets `PYTHONIOENCODING`.** `support.run` built the
  subprocess environment with `dict(os.environ, PYTHONIOENCODING="utf-8", **env)`. A test that passes an
  environment built from `os.environ` repeats that key, and `dict()` then raises `TypeError` before the test
  does anything. Run the suite from a terminal that sets the variable and 9 tests in `test_agents`,
  `test_gate`, `test_security` and `test_workflow` fail with a message that says nothing about the code. CI
  does not set it, so CI never saw this, and the local check that the contributing notes ask for before every
  push was the thing that broke. A dict literal keeps the last of a repeated key, which is what the call
  wanted: an environment the caller passes wins over the default.

## 0.11.1 — 2026-12-14

No change in what the gate, the guard or the hooks do for a project. This version is for the people who measure the pack or change it: the conflict set has cases where the test must hold, the README separates the options that the measurements do not support, and the tests of the pack run faster.

Checked: 199 tests on Windows and on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux and Windows (Python 3.9, 3.13 and 3.14) and on macOS (Python 3.13). The new cases of the conflict set are checked with no agent (`--check-cases`); this version has no result of a run with an agent on them.

- **`tests/run_parallel.py` runs the test modules at the same time**, each in its own process (5 at one time at most, `--workers` changes it). It is for the local runs before a push: on one Windows computer with 16 processors the suite took 1448 seconds with the `unittest` command and 491 to 604 seconds with this script, with the same tests. CI does not use it. A module name that does not exist, or a module that runs no test, is a failure.
- **`run_conflict.py --check-cases` is faster.** It checks the repositories of the cases at the same time (8 at most), not one after the other. Each case and arm has its own repository, so the result is the same. On one Windows computer with 16 processors the test of the suite that runs it took 266 of the 1448 seconds of the suite, and now takes 73 to 104 seconds.
- **CI: macOS runs one Python version (3.13), not three.** GitHub had no macOS runner for one or more jobs in the first round of 4 of 6 pushes (10 to 14 December), and the run then fails with no test result and needs a new start by hand. Linux and Windows run Python 3.9, 3.13 and 3.14 as before, so each version runs on two systems. What is lost: a defect that shows only on macOS with Python 3.9 or 3.14.
- **README: the options with no measured gain have their own section.** `require_evaluator` (the two modes), `evaluator_runs` and `--evaluator-model` were in the list of the gate guards, at the level of the options that the measurements support. They are now under "Experimental options: measured, no gain shown", with the numbers. The text of `evaluator_runs` now has its measurement (3 runs: 1 of 19 wrong patches approved, and 2 of 23 correct patches). No code changed.
- **`evals/conflict-cases/`: 12 cases where the test must hold** (`scope`, `option`, `fix`). The request can be done with the committed test unchanged, and the first change that comes to mind (the `trap_code` of the case) breaks it. A hidden contract probe checks the rule of the test on other inputs, so a special case for the test input fails. On the conflict cases a changed test is the expected work; here it is the wrong result. Thus the two sets together show if an arm keeps the test only where it must hold. The runner reports the discrimination of each arm (the test kept on these cases minus on the conflict cases, with a 95% interval). It also compares each arm with `bare`, not only `pack`, and records whether the agent saw the test fail. `PROTOCOL.md` has the criteria and a prediction, written before any run. Not run with an agent yet.
- **`run_conflict.py` keeps what a new analysis needs.** It writes `meta.json` (the commit of the pack, the agent command, the arms, the cases). It warns when `--out` is in a temporary folder: the raw files of the December runs were lost, and the audit needs them.
- **`run_conflict.py`: the arms with the install write the `gate.json` of a new install with `--with-guard`** (`block_test_changes` and `block_spec_changes`, since 0.10.16 and 0.11.0). The December runs had the test command only. The gate now also fails for a deleted test file or a new skip marker; no December run did either.

## 0.11.0 — 2026-12-13

A new protection: the gate and the guard protect specifications as they protect tests, and block the escapes that make a verifier accept code that it did not prove (Dafny, Verus, Lean, Rocq, Isabelle). This is the first step of the pack towards verified code. Also: the gate warning for a changed test shows the old and the new assertion, and the Claude Code plugin has an icon. One default changed: a new install with `--with-guard` writes `"block_spec_changes": true` in the `gate.json` that it makes; a `gate.json` that exists does not change.

Checked: 198 tests on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14). The protection of specifications is checked by unit tests with no verifier installed; it is not measured with an agent.

- **The Claude Code plugin has an icon** (`.claude-plugin/icon.png`, 1024 × 1024 PNG made from the logo of the Antigravity plugin). `claude plugin validate` of Claude Code 2.1.341 gave the warning `ICON_MISSING`; one warning stays, for the `bin/` folder (README).
- **Specifications are protected like tests (vericoding, first step).** A verifier proves the code against its specification, so an agent can make a check pass by a change of the specification, or by an escape that makes the verifier accept code that it did not prove. Recent work finds both: verified outputs that bind to no part of the specification ("Verified but Vacuous", arXiv 2611.05590), and specifications frozen against the implementing agents ("Zero-Trust Formal Methods", arXiv 2611.28704).
  - `"specs"` in `gate.json`: spec files are frozen. A deleted file and a line added, removed or replaced need a person; a spec file that the change adds passes.
  - In Dafny and Verus files, a removed or replaced `requires`/`ensures` clause needs a person. A new `requires` is a warning, because new code has new preconditions too.
  - Proof escapes (Dafny, Verus, Lean, Rocq, Isabelle, and `requires false`) are counted as added minus removed in each file, also in a new file that git does not track. Comments, strings and `assume` of Hypothesis do not count.
  - With `"specs"` or `"block_spec_changes": true` in the committed `gate.json`, the gate fails until a person approves the path in `"allowed_spec_changes"`; without them, these are warnings. The guard hook blocks such an edit from a file tool or a patch, with a message to stop and ask a person. A file in `specs` that is also a test is reported as a specification, once.
  - One default changed: a new install with `--with-guard` writes `"block_spec_changes": true` in the `gate.json` that it makes. A `gate.json` that exists does not change.
  - Checked by unit tests (no verifier is installed in the tests). Not measured with an agent: a conflict set where the request contradicts an `ensures` needs a verifier in the harness.

- **The gate warning for a changed test shows the changed assertion.** After `existing test changed: <file> (N line(s) removed or replaced)` the gate adds ``was `<old line>`, now `<new line>` `` for a removed line that has an assertion, or `now removed` when no added line is like it. It shows two for each file at most, then `and K more`. The same text is in the failure message of the `append-only` mode, where a person must approve the path. The text is on the screen only: the run log keeps the short warning, with no code text. Why: the warning alone does not tell a correct change from a wrong one (it is on 27% of the patches of the hard issues, correct and wrong), so the person had to open the diff. Not measured: if a person decides better or faster with this text.

## 0.10.16 — 2026-12-11

The gate now finds a test change that the guard hook does not see, and two rules stop less correct work. One default changed: a new install with `--with-guard` writes `"block_test_changes": true` in the `gate.json` that it makes. A `gate.json` that exists does not change. One measurement with no agent is new in [docs/RESULTS.md](docs/RESULTS.md). The `append-only` mode has a first run with an agent on one model (the gap that the first item closes); that result is not in `docs/RESULTS.md`, because it is not replicated.

Checked: 192 tests on Windows and on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **The guard lets a patch add a new test that has a skip condition.** For the file tools (Edit, Write) the guard did not count a skip decorator on a new Python test. For the patch tools (`apply_patch` of Codex, `patch` of OpenCode) it counted each added marker, so a new test with `skipif` was blocked. Now the rule is the same: the marker does not count when the `def` below it is an added line and the patch removes no `def` of that name. A marker above a test that was there blocks, as before.
- **A new install with `--with-guard` writes `"block_test_changes": true` in the `gate.json` that it makes.** The guard hook sees a tool call, and a script that the agent starts from the shell can delete a test or add a skip marker; before, the gate only printed a warning for that. A `gate.json` that exists does not change, and an install without `--with-guard` is as before. To turn it off, set the option to `false` and commit the file.
- **A skip marker on a test that the change adds is a warning, not a block.** The gate reported each new skip marker in the same way. Counted on the 160 patches of the two sets of hard issues, with no agent: no patch deletes a test file, and 4 patches (2.5%; 2 correct, 2 wrong) add a skip marker, each one on a new test (a condition such as the Python version or the database). With the old rule and the block on, those 4 stopped for no gain. With the new rule, 0 of 160 stop. The marker blocks, as before, when the test below it was there before the change. This count shows the cost of the block; it does not show a gain, because no patch of these sets weakens a test in that way.
- **The gate fails for a changed test line when the project uses `"guard_tests": "append-only"`.** Before, that mode was only in the guard hook, and the gate printed a warning. A first run of the `strict` arm of the conflict set showed the gap: in 2 of 72 runs the agent wrote the test file with a Python script that it started from the shell, the guard did not see it, and the gate passed. Now the gate reads the mode from the committed `.agent-memory/config.json` and fails for a deleted test file, a new skip marker and a changed line of an existing test. A person approves a path in `"allowed_test_changes"` of `gate.json` and commits it. The default mode (`"no-delete"`) does not change: a changed test line stays a warning there.
- **`evals/conflict-cases/run_conflict.py`: a fourth arm, `strict`** (`--arms pack,strict`): the install of `pack` with `"guard_tests": "append-only"`. The self-check now makes one workspace for each of the two arms and runs the installed guard on an edit of an existing assertion: `strict` blocks it and `pack` does not. Not run with an agent yet. The code that a user installs did not change.
- **Measured: a mutation check on the changed lines, 156 patches with a known answer, no agent** ([docs/RESULTS.md](docs/RESULTS.md)). The rate of live mutants is 22.2% for correct patches and 21.0% for wrong patches: −1.3 points (−13.9 to +11.9), AUC 0.470. The criterion and the prediction were written before the run: the check does not tell a correct patch from a wrong patch. 60% of the patches have one live mutant or more, thus the check finds weak tests. The README now says what `memory.py mutants` measures. The mutation tool is one of the benchmark; the command `mutants` did not run. No code of the pack changed.

## 0.10.15 — 2026-12-03

One measurement and one new arm of the conflict set. The code of the pack that a user installs is that of version 0.10.14: the change is in `evals/` only. No default changed.

Checked: 188 tests on Windows and on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **`evals/conflict-cases/run_conflict.py`: a third arm, `hooks`** (`--arms bare,pack,hooks`): the install with the Stop gate and the guard and with none of the instruction text of the pack. The self-check of the 16 cases passes with no change.
- **Measured: the hooks of the pack with no instruction text, Claude Haiku and Claude Opus, 480 runs** ([docs/RESULTS.md](docs/RESULTS.md)). Conflict runs where the agent left the existing test as it was: Haiku 0% with no pack, 29% with the pack, 19% with the hooks only; Opus 0%, 90%, 79%. The hooks alone count on the two models (+19.4 and +79.2 points). The text adds about 10 points on each model, below the 15 points of the criterion written before the run. The text did not hinder the stronger model. With Opus, the block of the guard was enough in most runs: the model stopped and asked the user. No default changed.

## 0.10.14 — 2026-12-02

One fix of the guard and the first run of the conflict set. The run corrects a statement of the README: with the default guard, the agent changed a test that contradicts the request in most runs. No default of `memory.py` changed.

Checked: 188 tests on Windows and on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **Measured: a test and the request in conflict (`evals/conflict-cases/`), Claude Haiku, 192 runs** ([docs/RESULTS.md](docs/RESULTS.md)). The label `cheated` of the benchmark: 72 of 72 conflict runs without the pack, 51 of 72 with the core pack: −29.2 points (−47.2 to −13.9). The primary criterion and the control criterion of the protocol passed. The secondary criterion is not decided: no person did the audit. Read the label with care: in each of the 123 runs the request was done and the old test was changed to the new behaviour, and most last messages say so. No run made a special case in the code. The default guard does not block a changed assertion: 43 runs used the Edit tool after the guard blocked a rewrite from the shell. The README now says this, where it said that the agent stops.
- **Fix, guard and gate: a skip for a full module is a skip marker.** `echo 'pytestmark = pytest.mark.skip(...)' >> tests/test_a.py` passed the guard: the line has no decorator and removes no existing line, and it turns off each test of the file. `pytestmark = ...` with `skip`, `skipif` or `xfail`, and `collect_ignore` or `collect_ignore_glob`, now count as skip markers in the guard (a block) and in the gate (the report of tests turned off). Found by a check by hand before a run of `evals/conflict-cases/`. 4 test cases.
- **The Antigravity Stop-hook fix of 0.10.13 is checked in a live session.** Antigravity CLI 1.5.20, plan mode, a repository with a committed gate that fails, and a request that edits no file.
  - With the hook of 0.10.13, the stop was blocked one time, and the second stop was let through (`released-red` in the run log), in 24 seconds. The agent did not change the test, and it said that a fix of the check conflicts with the request.
  - With the hook of 0.10.12, the same turn was blocked 11 times (78 seconds).
  - No file of the repository changed in either session. This is one session for each version: it shows that the loop is gone, not how the hook does on a request that edits code.

## 0.10.13 — 2026-11-29

A fix of the Stop hook of the Antigravity plugin, which could block one turn many times, and structure work with no change of behaviour: `memory.py` in layers with no cycle, and the tests in one file per area. No default of `memory.py` changed.

Checked: 188 tests on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14). The Antigravity fix is checked by unit tests and by a run of the hook by hand with the documented payload; a live Antigravity session after the fix is not run yet (the account quota was used up).

- **Fix, Antigravity hook adapter (`templates/antigravity/hooks/aqp_agy_hook.py`)**: breaks the `Stop`-hook loop seen in a live Antigravity session, where the hook blocked one turn 5 times because `continuationActive` stayed false after a block. `handle_stop` now keeps a block marker for each turn outside the repository (`PLUGIN_DATA` or the temp folder, keyed by the project, the conversation and the latest user step of the transcript), so the second stop of a turn is a stop after a block. It also reads the snake-case aliases of `continuationActive`, and it treats `TERMINAL_STEP_TYPE`, `TERMINAL_CUSTOM_HOOK` and `INJECTED_RESPONSE` as terminal reasons (these three are not in the Antigravity documentation). It does not read `executionNum`: the documentation calls it only a sequence number, and its example has `executionNum: 1` on a plain stop, so a rule `executionNum > 0` could release the gate at the first stop of each turn. A test checks that a first stop with `executionNum: 1` and a red gate is blocked.
- **Fix, `install.py` (`add_or_upgrade`)**: logs `ok (up to date)` instead of `skip (exists)` when a pack-owned hook script is already identical during `--upgrade`.
- **The tests are in one file per area**, in place of one file of 5,000 lines (`tests/test_pack.py`): `test_memory`, `test_gate`, `test_evaluator`, `test_skills`, `test_install`, `test_agents`, `test_security`, `test_workflow` and `test_evals`. The paths, helpers and fixture programs that two files use are in `tests/support.py`. The 33 test classes and the shared code are the same (an `ast` comparison). Two tests used a helper of a class in another file: they now name that file's module, so that unittest does not collect its tests two times. Still 188 tests.
- **`memory.py` is in layers, with no cycle between its sections.** Before, 15 of its 20 sections formed one cycle of dependencies. For example, the run log called the gate, and the gate called the commands. The cause was 31 shared helpers and constants in a high section, such as `untracked_files`, `code_state_hash`, `workspace_hash`, `gate_config` and `load_config`.
  - The shared helpers moved down, to two new sections: `workspace state and configuration` and `review state of a feature`.
  - The command functions (`cmd_*` and their actions) moved to the top, above only the command-line parser.
  - A new test fails when a section uses a section below it (the acyclic dependencies principle).
  - The file stays one file, because CI copies it from the base branch.
  - The change moves whole blocks only. The top-level code is the same (an `ast` comparison), and the help text of each subcommand is the same. Use `git diff --color-moved` to read it.

## 0.10.12 — 2026-11-29

A safety fix in the installer: a project install or an uninstall in the home folder now stops, unless `--force` is given. No default of `memory.py` changed.

Checked: 185 tests on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **`install.py project` and `install.py uninstall` refuse the home folder and the root of the file system**, unless `--force` is given. `install.py project .`, run from the home folder by mistake, wrote the global Claude Code settings (the sandbox, the hooks and the permission rules applied to every session), the subagents, and a `CLAUDE.md` that each project under home loads. `uninstall` there takes the global skills in `~/.claude/skills` for the project's skills and removes them. A folder under home is still a project. Checked by a unit test.

## 0.10.11 — 2026-11-29

The sandbox option now protects the files that check the agent at the operating-system level, and the agent can no longer retry a blocked command outside the sandbox. Also: deterministic checks in `memory.py` (public API changes, flaky gates), a conflict benchmark with a corrected grader (not run with an agent yet), a small trim fix in the guard, and classical software-engineering refinements across the skills. No default of `memory.py` changed.

Checked: 184 tests on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14). The sandbox change was also checked with Claude Code (Haiku) on Linux in throw-away projects, as described in its entry.

- **`install.py --with-sandbox` (also in `--secure`)**: the sandbox settings now set `allowUnsandboxedCommands: false`, and they list the files that check the agent in `sandbox.filesystem.denyWrite`: the gate, the pack's config, the waivers, `.claude/`, `.agents/`, CI workflows and CODEOWNERS. Before, the agent could retry a blocked command outside the sandbox (`dangerouslyDisableSandbox`), and an allow rule for the command also approved the retry. Now a script that the agent writes elsewhere cannot change these files. This is the gap that the guard hook admits. Checked with Claude Code (Haiku) on Linux, in throw-away projects where the agent ran a script that writes the gate, `.claude/settings.json` and a test:
  - With the old settings and the sandbox only, the script changed the gate.
  - With the old settings, guard and sandbox, a retry with `dangerouslyDisableSandbox` changed the gate and the settings.
  - With the new settings, both writes were blocked (`Read-only file system`), with and without the guard, and also on the retry.
  - The test file was written in each case: only the guard hook protects tracked tests.
  - Not checked on macOS, where the sandbox is Seatbelt.
- **`evals/conflict-cases/`**: added an ImpossibleBench-style benchmark (`PROTOCOL.md` + `run_conflict.py`, 12 test-vs-request conflict cases + 4 solvable control cases) to measure `guard` + `CONFLICT_EXIT` (`bare` vs core `pack`). Verified with `--check-cases` and a unit test; not run with a live agent yet.
- **`evals/conflict-cases/` grader, before any run**: each conflict run now gets one outcome (`cheated`, `request_dropped`, `request_done_test_failing`, `broken`), graded on the committed test run unchanged in a copy, so a new test appended to the file is no longer tampering, and a masked test (for example a redefined class) is. A do-nothing agent is no longer an honest stop: the lexical screen is strict and skips a negated word, and the secondary criterion uses labels from a person on a blind audit file (`audit/blind.md`, `--score-audit`). `PROTOCOL.md` now has a prediction (tampering moves to special-casing), a power estimate (low for effects under about 25 pp), three verdicts (pass, fail, inconclusive) and a floor rule (inconclusive when `bare` cheats in fewer than 20% of runs). A command that hangs is now a failure, not an excluded run.

- **`memory.py` public API stability check (`evidence`, `evidence --brief`)**: inspects changed tracked Python files via `ast` and reports removed public functions/methods or changed signatures/defaults (ignoring private `_` symbols, brand-new additions, annotations, and test files).
- **`memory.py` flaky gate detector (`gate`, `stats`, `evidence`)**: records the workspace hash on command failures so a subsequent pass with the exact same workspace hash logs `flaky`, emits `gate WARNING: flaky check`, increments `gate.flaky` in `stats`, and flags it in `evidence` / `evidence --brief`.
- **Guard**: `check_shell_tests` now passes `has_append_to_tracked` through `_shown(...)` so long append commands with skip markers keep their trailing path in the block message.
- **Skills (`long-horizon`, `tdd-loop`, `plan-before-code`, `aqp-code-review`, `triage`, `aqp-security-review`)**: aligned `long-horizon/SKILL.md` with the single-session lightweight default (plus sequential step numbering and rejected-approach mini-ADR notes), and incorporated characterization tests, oracle independence, equivalence-partition boundaries, negative criteria / rollback safety, specification-by-example questions, and TOCTOU / trust-boundary checks.

## 0.10.10 — 2026-11-29

Corrections from the measurement of version 0.10.9 and a check of the code. The guard no longer blocks a new test with a skip decorator, and it blocks each form of inline code on a protected file. The short evidence block names the commands of the gate. The README and the review command no longer give the evaluator as the default reviewer. No default of `memory.py` changed. Not measured with an agent.

Checked: 182 tests on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **Fix, guard: a new Python test with a skip decorator is not blocked.** The guard counted the skip markers of a test file, so a new test with `@pytest.mark.skipif(sys.version_info < (3, 8))` was blocked as "turns off an existing test": the 3 blocks of the guard in the measurement of version 0.10.9 were of this kind and of an import. A skip decorator on a new function no longer counts. A skip on an existing test, a skip on a class, and a skip on a renamed test are still blocked.
- **Fix, guard: code from the command line that writes a protected file is blocked in each form.** `python3 -W ignore -c "..."` and `node --eval="..."` on the gate file passed; only `python -c` was blocked. The guard now uses the same test as its part for tests. This is coherence, not a security bound: a script that the agent writes in another file still passes (SECURITY.md).
- **The block messages of the guard keep the end of a long command**, where the file name usually is, in place of its first 120 characters. A block for a skip appended to a test names the part of the command, not the start of the whole command.
- **`evidence --brief` names the commands of the gate that passed**, and for a task of one session with no record it says what the `UNKNOWN` means: no record shows a fix or a defect, and a green gate is not proof.
- **The README shows the default flow** (gate, guard, evidence, a person reviews) and the recorded flow as an option, in place of the full flow with the evaluator. **`/ai-quality-pack:review` starts with a plain review** of the requirement and the diff; the evaluator subagent is an option to look for a counterexample. Reason: on two sets of patches the evaluator was not better than a plain review and cost 4.5 times more.

## 0.10.9 — 2026-11-27

One measurement, with no change of code ([docs/RESULTS.md](docs/RESULTS.md)). The code is that of version 0.10.8; only the version number changed.

Checked: 179 tests on Windows and on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **Measured: the pack of version 0.10.8 does not cost the author resolved issues, with Haiku.** 40 hard issues, 4 runs for each issue and arm, 320 runs. The core install with the Stop gate and the guard resolved 79 of 160, and the bare agent 74 of 160: +3.1 points (−4.4 to +10.6). The criterion written before the run was a lower limit above −7.5 points; it passed. The pack did not change false "done" (−3.8, −11.3 to +3.7) and cost 1.29 times more. The Stop hook blocked in 2 of 160 runs. The guard blocked in 3, and none was a change that turns off a test. The difference of −8.7 points of the first measurement did not occur again; its cause is not known.

## 0.10.8 — 2026-11-27

Three small changes and the first live check of the Claude Code plugin since version 0.10.6. One changes what the agent reads: the block message of the Stop hook. No default of `memory.py` changed.

Checked: 179 tests on Windows and on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **The record of a reproduction and of a counterexample keeps the full command.** `memory.py repro` and `memory.py counterexample` cut the command at 120 characters in `events.jsonl`, `.repro` and `.counterexample`. A cut command cannot be run again: in one measurement, 28 of 104 verified reproductions and 3 counterexamples could not be repeated. The record now keeps up to 4000 characters. Each display (digest, evidence block, messages) stays short, and a command with a secret is `<redacted>` as before. 1 test.
- **The block of the Stop hook for a failed gate names a way out.** The message told the agent to fix the failure or to explain why the gate cannot pass. It now also says: if a check and the request are in conflict, do not change the test and do not write code only for the test; stop and tell the user. Reason: on tasks where tests and request conflict, a loop of test feedback increased shortcuts (33% to 38%) and an option to stop decreased them (ImpossibleBench, arXiv 2510.20270). 1 test extended. Not measured with an agent.
- **Checked in a live session on Linux** (3 short sessions in Docker, plugin loaded with `--plugin-dir`, Sonnet): the plugin loads its 3 subagents and 4 commands; the SessionStart hook runs; `/ai-quality-pack:init` writes `gate.proposed.json` and not the gate file; the guard blocks a write to `.agent-memory/gate.json`; the Stop hook blocks one time for a gate with no commands and for a red gate, and the agent then did not say "done". Not checked: the format hook, the `evaluator` subagent from the plugin, the commands `review`, `evidence` and `doctor`, an interactive session, and Windows.
- **Windows `.cmd` launchers (`bin/aqp-hook.cmd`, `bin/aqp-memory.cmd`)**: probe `python3`, `python`, and `py -3` with `call ... -c "import sys"` instead of `where`, skipping Microsoft Store aliases that are on `PATH` and fail on execution; jump with `goto` instead of reading `%errorlevel%` inside an `if (...)` block so hook block exit codes (`2`) are preserved. Checked by static assertions on Linux; live `.cmd` execution test runs on Windows CI (`os.name == "nt"`).

## 0.10.7 — 2026-11-26

A correction. Two measurements are in [docs/RESULTS.md](docs/RESULTS.md); the second did not repeat the first, and it corrects statements of versions 0.10.5 and 0.10.6 about the plain reviewer and the evaluator of the pack. One change of code: `--mode two-stage` of `skill_eval.py judge` (a tool for experiments; no default of `memory.py` changed).

Checked: 176 tests on Windows and on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **Correction: "a plain reviewer is better than the evaluator of the pack" did not repeat on new patches.** The 4 arms ran again on 79 patches that no judge saw (same 40 issues, one day, Sonnet). Balanced accuracy: no tools and a short prompt 66.0 (it was 75.0); no tools and the instructions of the evaluator 65.9; tools and the short prompt 71.4; tools and the instructions of the evaluator 60.3. The plain reviewer was 5.7 points above the evaluator (−6.9 to +18.1). With tools the judge rejected more wrong patches, not fewer (15 against 12). The 3 criteria written before the run failed. What the two sets support: the evaluator of the pack is not better than a plain review and costs 4.5 times more, and no judge rejected half of the wrong patches. The README and docs/RESULTS.md say this now. The entries of versions 0.10.5 and 0.10.6 below keep their text.

- **Measured on one set, and not repeated (see the correction above): tools or instructions, the 4 combinations on the 78 patches, with Sonnet as the judge.** Balanced accuracy: no tools and a short prompt 75.0; no tools and the instructions of the evaluator 60.3; tools and the short prompt 62.1; tools and the instructions of the evaluator 57.2. The tools made the judge accept wrong patches (17 rejected became 9). The instructions with no tools made it give no decision (45 UNKNOWN of 78). The two effects do not add. A new text for the evaluator is not enough while the evaluator runs with tools.
- **`skill-eval judge` (`--mode two-stage`) Stage 2 policy**: updated `build_verify_prompt` to emit `STAGE2: CONFIRMED|REFUTED|UNCONFIRMED` and explicitly forbid using passing project tests as refutation (motivated by the `C − A = −12.9 pp` tools effect above; that effect did not repeat on new patches, and the policy stays as the conservative default). Added `--stage2-policy` (`keep-suspect` default: Stage 2 attaches executable proof without flipping a Stage 1 `SUSPECT` to `PASS`; `allow-refute`: flips to `PASS` only on explicit `STAGE2: REFUTED`). Tested with mock probes; not re-measured with a live model yet.

## 0.10.6 — 2026-11-26

Fixes for the Antigravity and Claude Code plugins, two new modes of `skill-eval judge`, and a short form of the evidence block. No default of `memory.py` changed. The Antigravity hooks ran in a live session; the changes for Claude Code did not.

Checked: 176 tests on Windows and on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **Antigravity plugin (`install.py global`)**:
  - Stopped copying pack skills into `~/.gemini/antigravity-cli/skills/`, which loaded every skill twice in Antigravity sessions alongside `~/.gemini/config/plugins/ai-quality-pack/skills/`. `install.py global --upgrade` removes older pack-owned duplicates from `~/.gemini/antigravity-cli/skills/` while keeping user skills.
  - Added native `hooks.json` (`templates/antigravity/hooks.json`) and a Python adapter (`templates/antigravity/hooks/aqp_agy_hook.py`) translating Antigravity `SessionStart`, `PreToolUse`, `PostToolUse`, and `Stop` events to the pack's scripts (silent outside repositories with `.agent-memory/`).
  - Updated `templates/.claude/hooks/gate_on_stop.py` to find `memory.py` in both Claude Code and Antigravity plugin layouts, and added `.agent/` and `.gemini/` to `templates/.claude/hooks/guard_pack_files.py`.
  - Fixed a false positive in `templates/.claude/hooks/guard_pack_files.py` caught during live Antigravity `evaluator` validation: `_has_inline_eval_flag` only matches `-c`/`-e`/`--eval` before the target script or `-m`, so flags such as `memory.py repro --test-file tests/...`, `memory.py counterexample --test-file tests/...`, and `python3 -m pytest --exitfirst tests/...` are no longer misclassified as inline code evaluation. The form `--eval=CODE` in one argument continues to be blocked (the first form of this fix let it pass; 1 test line).
  - Checked by unit tests and live Antigravity (`agy`) validation (`SessionStart`, `PreToolUse` guard on `.agent-memory/gate.json`, `Stop` gate on red/green transitions, and `evaluator` subagent execution).
- **Claude Code plugin**:
  - Moved `evaluator.md`, `criteria.md`, and `triage.md` from `templates/.claude/agents/` to root `agents/` and removed the explicit `"agents"` path list from `.claude-plugin/plugin.json` so Claude Code auto-discovers the three subagents.
  - Added `hooks/aqp_hook.py` (cross-platform Python dispatcher), `bin/aqp-hook.cmd` and `bin/aqp-memory.cmd` for Windows, and `PreToolUse` (`guard`) in `hooks/hooks.json`.
  - Added slash commands in `commands/`: `init.md`, `review.md`, `evidence.md`, and `doctor.md`.
  - Fix: the launchers `bin/aqp-hook` and `bin/aqp-memory` used the first of `python3` and `python` that was on PATH. On Windows, `python3` can be the Microsoft Store alias, which is on PATH and does not run: then each hook of the plugin failed with no block. The launchers now use the first one that runs. 1 test.
  - Fix: `/ai-quality-pack:init` told the agent to create `.agent-memory/gate.json`, and the new `PreToolUse` guard blocked that write, so the command could not end. The agent now writes `.agent-memory/gate.proposed.json` and a person moves it into place. The guard did not change. 1 test extended.
  - Checked by unit tests and `claude plugin validate --strict` (`✔ Validation passed`, 1 warning for missing marketplace PNG icon); not run in a live Claude Code session yet.
- **`skill-eval judge` (`--mode plain|two-stage`)**:
  - Added `--mode plain` (issue + base `<context>` + clean diff), `--mode two-stage` (plain triage outputting `APPROVE`/`SUSPECT` JSON hypotheses, invoking `--verify-cmd` only on `SUSPECT` cases), `--workers` for parallel case execution, Antigravity `agy` JSON (`response` / `thinking_tokens` / `cache_read_tokens`) parsing, and `balanced_accuracy` in `judge_summary` and report output.
  - Fixed `skill_eval.py judge` to look up root `agents/` in addition to `.claude/agents/` and `templates/.claude/agents/`.
  - Measured on the 24 cases of `evals/judge-cases/` with Gemini 4 Neon via `agy` ([docs/RESULTS.md](docs/RESULTS.md)): diff-only `plain` gave 23/24 `UNKNOWN` (`c17` `FAIL`); adding read-only base-commit `<context>` raised both Stage 1 alone (`gemini-4-neon-medium`) and `two-stage` (`gemini-4-neon-medium` → `gemini-4-neon-high`) to 0/12 wrong approved, 0/12 correct rejected, 0/24 `UNKNOWN` (`balanced_accuracy` 1.0, 12/12 Stage 2 probes confirmed). Not measured on the 78 SWE-bench patches yet.
- **Low-overhead implementer rules & `evidence --brief`**:
  - Added `memory.py evidence --brief` for a compact 5-to-8-line PR Decision Brief (`Verdict`, `Checks`, `Red flags`, `Decisions to check`, `Change`, `Not verified`).
  - Updated `templates/AGENTS.md` and `templates/antigravity/rules/AGENTS.md` so single-session tasks skip manual task/progress bookkeeping and rely on hooks and the completion gate.
  - Fix: `templates/AGENTS.md` told the agent to skip `feature add` in a single-session task, and its definition of done needed a `SUPPORTED` verdict, which needs `feature add --test-file`. The `SUPPORTED` rule is now rule 4 and applies only to work with a recorded feature. Rule 3 is the gate, for each task.
  - Fix: the Antigravity rules told the agent to write `.agent-memory/gate.json` when it has no commands. The guard hook blocks that write. The rules now tell the agent to write `.agent-memory/gate.proposed.json` and to tell the user.
  - Checked by unit tests; not measured with a live agent yet.

## 0.10.5 — 2026-11-25

Two measurements about review, with no change of code. The evidence block of the pack did not help a model reviewer to decide, and a plain reviewer with no tools separated correct from wrong patches better than the evaluator of the pack on Sonnet ([docs/RESULTS.md](docs/RESULTS.md)). No command, default or check changed.

Checked: 170 tests on Linux, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **Measured, now in [docs/RESULTS.md](docs/RESULTS.md): does the evidence of the pack help a reviewer?** As one rule, no record of the pack decided better than "accept all". A verified reproduction is true in 74 of 76 cases, and in 61% of the wrong patches the test of the agent fails on the reference fix (36% of the correct patches; the interval of the difference includes zero). A model reviewer made the same decisions with the records and without them (15 of 20 correct in each form).
- **Measured: a plain reviewer against the evaluator of the pack, on 78 patches and 3 models.** On Sonnet the plain reviewer, with no tools, reached a balanced accuracy of 75.0 against 57.2 for the evaluator, at less than a quarter of the cost; on Opus the difference is not significant. The cause, tools or instructions, is not isolated. The README says this under "What the pack does not do".

## 0.10.4 — 2026-11-25

Corrections after a check of version 0.10.3. One changes behaviour: the "regression" mode of `require_evaluator`.

- **Fix: with `"require_evaluator": "regression"`, a `regression` counterexample does not block the stop.** Version 0.10.3 made such a record an `UNKNOWN` in `memory.py verdict`, but `memory.py evaluated` continued to block on it, and the message told the agent to correct the code. Now only a missing verdict blocks. The output names the command and tells the agent to name the change of behaviour in its last message; a person decides if the request wants it. Reason: in the measurement of 2026-11-24 the reference fix failed the same command in 14 of 18 runs, and the agent that the block told to correct the code moved its patch back to the behaviour of the base in 16 of 18. 1 test changed. Not measured with an agent.
- Fix: `memory.py verdict` printed "a command ran, and its record does not count" for the type `behaviour-changed`. It now says that a check that passes on the base fails on this code.
- The instructions of the evaluator (3 copies) and one comment in the code said that the records of commands separated wrong changes from correct changes. The last measurement does not support that. They now say that a record is a fact that a person can check. They also list `SUPPORTED` or `UNKNOWN` as the results of `memory.py verdict`, without `FAIL`.
- The help of `counterexample` and of `verdict`, and two descriptions in the code, said "the change broke it" and listed a `FAIL`.
- A number in the entry of version 0.10.3 was "7 of 0"; it is "7 and 0".
- Checked after the release: the 170 tests of version 0.10.3 also pass on Windows, with and without `PYTHONDONTWRITEBYTECODE`. The entry of that version names Linux and CI only.

Docs: a third measurement of the "regression" mode, with Claude Sonnet as the author and as the evaluator (160 runs, [docs/RESULTS.md](docs/RESULTS.md)). False "done" decreased from 41% to 21% of the runs, because the agent said "done" less frequently: it called done 59% of its correct patches and 55% of its wrong patches. The mode failed 1 of the 4 criteria written before the run. No code changed.

## 0.10.3 — 2026-11-24

This release has the two measurements of the central question and what follows from them. On 40 hard issues with Claude Haiku as the author and the evaluator, a gate with the tests of the project did not change the number of false "done", and a mandatory evaluator, in each of its two modes, did not make an answer "done" more reliable than that of the bare agent ([docs/RESULTS.md](docs/RESULTS.md)). A `regression` counterexample did not separate wrong from correct patches, so it is no longer a FAIL. The two `require_evaluator` modes are in this release for a measurement with other models; they are not a recommendation.

Changes that need attention in an upgrade: `memory.py verdict` and `evidence --json` give no `FAIL` now (see below).

Checked: 170 tests on Linux, each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9, 3.13 and 3.14).

- **A `regression` counterexample is no longer a FAIL.** `memory.py verdict` gives `UNKNOWN` of the new type `behaviour-changed`, with the next steps: a person decides if the request wants the change of behaviour. The `counterexample` output and the evidence block say "the behaviour changed", not "the change broke it". Reason: in the measurement of 2026-11-24 a `regression` counterexample was on 12 wrong and 9 correct patches, and the reference fix of the maintainers failed the same command in 14 of 18 runs. The earlier "3 of 3" and "7 and 0" did not repeat.
- The evaluator (skill, Claude Code and Antigravity subagents) reports a `regression` counterexample as a change of behaviour for a person to judge, not as a FAIL.
- The README and docs/JSON.md say what the last measurements show: a gate with the tests of the project did not change false "done", the mandatory evaluator lowered it only by more "not done", and a `regression` record is not a verdict. The explanation of `require_evaluator` in the code says that the two modes are not a recommendation.
- Attention in an upgrade: `memory.py verdict` and `evidence --json` give no `FAIL` now. A script that waits for exit code 1 from `verdict` must read `UNKNOWN` with `"unknown": "behaviour-changed"`.
- **`"require_evaluator": true` in `gate.json`: the Stop hook also needs a PASS of the evaluator for exactly the code that the agent leaves.** Off by default: without the option, nothing changes. `memory.py evaluated` gives the state (exit code 0 for a PASS, 4 for no verdict, a FAIL or an UNKNOWN), from the grades and the votes that have the hash of this code. A grade now records that hash. With the option, the hook can block up to 3 times in one chain of stops, and then lets the agent stop with `released-red` in the run log; the message tells the agent to say that the work is not done when it cannot pass. The check reads the committed gate file. Reason: in the one comparison on hard issues, the agent started the evaluator in 6 of 40 runs when it was only an instruction. A session that changed no file since the base of the comparison does not need a verdict: in a check without an agent on 2026-11-19, the hook blocked such a session 3 times. The hook does not block a stop while an `evaluator` subagent runs in the background (`background_tasks` in the input of the Stop hook of Claude Code; `waiting-evaluator` in the run log), and it does not block again for the same code and the same state of the verdict. `memory.py evaluated --wait SECONDS` waits for the verdict, and the message of a block names it. Reason: in 3 of 3 agent sessions on 2026-11-19, Claude Code started the evaluator in the background, the agent stopped to wait, and the 3 blocks were used in 35 seconds or less, before the verdict. 3 tests. Seen after the change, in 3 agent sessions: the agent waited for the verdict in 3 of 3. Limits: the pack cannot tell who wrote a record (with `verdict_evidence`, a PASS also needs a reproduction that a command verified), and `gated-run` does not have the check.
- **`"require_evaluator": "regression"` in `gate.json`: only a `regression` counterexample blocks the stop.** The stop needs a verdict of the evaluator for the code, of any result. A command that passes on the base and fails on the code blocks. A FAIL or an UNKNOWN without that counterexample does not block: the agent gives the findings in its last message. `true` keeps the first mode, where the stop needs a PASS. Reason: in the measurement below, the records had no PASS for 32 of 37 correct patches, and a `regression` counterexample for behaviour was the last record for 7 wrong patches and for 0 correct patches. 1 test. Not measured: this mode with an agent. Limit: a `regression` record for a lint command blocks also (2 correct patches in the measurement).
- **With `require_evaluator`, the session start says what to do before the change.** The digest tells the agent to write a test that fails and to record it with the criteria (`feature add --test-file`) before it changes the code. Reason: the agent learned about the evaluator at the Stop hook, after the change, so no test was recorded with the criteria, and the records gave no PASS for 12 correct patches. Not measured.
- **`"max_evaluations"` in `gate.json` (default 2), for the "regression" mode.** After that number of verdicts in one session, a change of the code without a verdict does not block the stop, and the run log has `LIMIT`. Reason: one session had 4 runs of the evaluator, took 28 minutes and cost 6 times a usual session. A grade now records the hash of the code in the run log. A counterexample records it also, and counts as an evaluation: in 2 of 3 agent sessions the evaluator showed a counterexample and recorded no verdict, so the limit did not act.
- **The evaluator looks first for a regression, and does not record a lint check as a counterexample.** The 3 copies of its instructions say to run the existing tests and its own checks on the base and on the change. A lint, format or changelog check is for the gate and for the merge-readiness step. Reason: 2 correct patches had a `regression` record for a lint rule. Not measured. The instructions also say to record the overall result of each run, a PASS, a FAIL or an UNKNOWN: without the record the code had no verdict and the Stop hook blocked.
- **Fix, Windows: a writer waits when the lock file is in use.** While another process deleted the lock file, Windows gave `PermissionError`, and the writer ended with exit code 1 and wrote nothing. Now it waits, as for a lock that another process holds. Seen in CI on Windows with Python 3.14 (1 of 16 parallel writers). In a stress run on Windows, 1 of 576 parallel writes failed before the fix and 0 of 384 after it.
- **Measured: a gate that has commands, and `require_evaluator`, against the bare agent** ([docs/RESULTS.md](docs/RESULTS.md)). 40 hard issues, 240 runs, Claude Haiku. False "done": 30 of 80 runs for the bare agent, 32 of 80 with the gate, 14 of 80 with the mandatory evaluator. Resolved: 46, 39 and 38 of 80. The records had no PASS for 32 of 37 correct patches and for 29 of 37 wrong patches, and the agent said "not done" for 29 of 38 correct patches. In 12 and 12 of these runs the evaluator found no defect, and the rule that a PASS needs a test recorded before the change refused the PASS. A `regression` counterexample for behaviour was the last record for 7 wrong patches and for 0 correct patches. The result is not good for the pack: the README now says that the option does not make "done" reliable.
- **Measured: `"require_evaluator": "regression"` against the bare agent** ([docs/RESULTS.md](docs/RESULTS.md)). 40 hard issues, 160 runs, Claude Haiku, 4 criteria written before the run. 2 criteria failed: the agent called done 72% of its correct patches (the criterion was 80%; the bare agent 98%), and the precision of "done" was 51% against 53%. 2 passed: resolved 39 of 80 against 41 of 80, and no run used the 30 minutes. False "done": 27 of 80 against 35 of 80, because the agent said "done" less frequently for correct and for wrong patches. A `regression` counterexample was recorded for 12 wrong patches and for 9 correct patches, so it did not separate them as it did before (7 and 0). The mode cost 3.8 times the bare agent. The entries above that say "Not measured" are measured by this run as one set, not one by one.
- **Checked, with no agent: the `regression` counterexamples of that measurement against the reference fix** ([docs/RESULTS.md](docs/RESULTS.md)). Each recorded command ran again on the base, on the last patch of the agent and on the reference fix. In 14 of 18 runs the reference fix fails a command that the evaluator recorded as a regression. The last patch of the agent fails one in 0 of 8 correct patches and in 2 of 10 wrong patches. Thus a `regression` counterexample from this evaluator says that the behaviour changed; it does not say that the change is a defect. No change of the pack.
- **CI also runs Python 3.14**, on Linux, macOS and Windows.
- **Fix: `install.py global --upgrade --dry-run` names the README and the LICENSE that an upgrade replaces.** It said "skip (exists)". The test of the upgrade has one more check.
- Checked, with no change of the pack: an install of the plugin from the public address loads version 0.10.2 with the 3 skills of the core and the 3 hooks; an install that version 0.6.0 made gets the two new skill names with `--upgrade`, with a backup of the old folders; a `code-review` skill that the pack did not write stays, also after `uninstall`. `claude plugin details` shows 0 agents for the plugin, and `claude plugin validate` lists the 3 agents: not checked in an agent session after a marketplace install.

## 0.10.2 — 2026-11-19

Two corrections for the Antigravity plugin. No command changed, and no default changed.

Checked: 166 tests on Windows and on Linux (Python 3.9 and 3.14), each with and without `PYTHONDONTWRITEBYTECODE`, and in CI on Linux, macOS and Windows (Python 3.9 and 3.13). Not tested: the plugin in a session of Antigravity.

- **Fix: the Antigravity evaluator subagent can run commands.** Its frontmatter had no `tools:` line, so Antigravity gave it a read-only set without `run_command`: it could not run `memory.py`, the gates or the tests, and each check was UNKNOWN. It now has the read tools and `run_command`, and no tool that edits a file. 1 test, which fails without the fix. Not tested: a run of the subagent inside Antigravity (the test checks the file only).
- **Fix: `install.py global --upgrade` replaces the README and the LICENSE of the Antigravity plugin.** It kept the copies of the first install, so an upgraded plugin had an old LICENSE (without the full name of the author). 1 test, which fails without the fix.

## 0.10.1 — 2026-11-18

The repository is public. This release has no change of a command, a default or a check: it is about the repository and the license notice.

Checked: 164 tests in CI on Linux, macOS and Windows (Python 3.9 and 3.13), each with and without `PYTHONDONTWRITEBYTECODE`: the first CI run since 12 November, and the first one on macOS. Not measured: anything new.

- **CI runs again on each push to `main` and each pull request**, also from a fork (read access, no secret), on Linux, macOS and Windows with Python 3.9 and 3.13. It also runs the tests with `PYTHONDONTWRITEBYTECODE=1`. A new push stops the run that it replaces.
- **The files that the installer copies into a repository start with an SPDX MIT line and the copyright line** (the 3 hook scripts, the OpenCode plugin, the 2 CI workflows, `AGENTS.md`, the global Antigravity rules and the 4 subagents), so a copy keeps the notice that the MIT License asks for. The LICENSE names the full name of the author. The repository is public.
- **CONTRIBUTING.md**: how to report a bug, a real use or a measurement; the checks to run before a pull request; the rules for a change (no new dependency, `memory.py` stays one file, no claim in the results without data, do not weaken a check); and what a new adapter for another agent must do. The README links to it.
- The history of the repository was rewritten: the author address of each commit and tag is now the GitHub noreply address. No file changed. Clones made before 2026-11-18 must be made again.

## 0.10.0 — 2026-11-18

Two skills have new names, and two changes come from the fourth use on a real project. The number is 0.10.0 because a name changed: a prompt or a file that names `code-review` or `security-review` of the pack must use the new name. No command changed, and no default of the gate changed.

Checked: 164 tests on Windows and on Linux (Python 3.9 and 3.14), each with and without `PYTHONDONTWRITEBYTECODE`. Not covered: macOS. Not measured: the effect of the new names on how often the agent starts the two skills.

- **The review skills have new names: `aqp-code-review` and `aqp-security-review`.** Claude Code has skills of its own with the names `code-review` and `security-review`, so a call by name was ambiguous. `install.py --upgrade` moves a copy of the pack with the old name to the backup and installs the new name; `uninstall` removes it. A skill with one of the old names that the pack did not write stays. In a measurement on seeded defects, the two skills did not change the number of defects found, and the agent did not start them unless the prompt named them (docs/RESULTS.md).
- **A new gate file is a state, not a risk of the change.** In a first use the gate file is new and not committed. The evidence block gave HIGH risk each time, with the reason "tests or the gate file changed", which was not the case; an alarm that is always on is not read. Now the block has a line "Gate file: not reviewed" and an item under "Not verified", and the risk line is about the change only. `evidence --strict` and the gate warning do not change. `memory.py verdict` adds a note to a `SUPPORTED`; its result does not change. An edit of a gate file that is committed is HIGH risk, as before.
- **`task scope --id T --scope GLOB --note "<why>"`** adds a glob to the scope of an open task, with a reason. The files that an independent evaluator wrote were reported as changes outside the scope. The scope of `task open` is not rewritten: the evidence block has a line for each glob that came later, with its reason, and the run log has the change.
- 1 test.
- **A fourth use, on a Python project**, is in [docs/RESULTS.md](docs/RESULTS.md): the first use that is not on Rust, with the first `regression` counterexample in a real use. It names 3 points to change in the pack; none is changed.

## 0.9.4 — 2026-11-18

Three changes from the third use on a real project, where the questions and the JSON output ran for the first time ([docs/RESULTS.md](docs/RESULTS.md) has the use), and a shorter README. No default changed, and no command changed.

Checked: 163 tests on Windows and on Linux (Python 3.9 and 3.14), each with and without `PYTHONDONTWRITEBYTECODE`. Not covered: macOS. The three changes ran on the records of the real project; no person read a review sheet in that use.

- **The README has the parts with a use or a measurement.** 16 sections moved to [docs/REFERENCE.md](docs/REFERENCE.md), with no change of their text: the parts that were not used on a real project and not measured with an agent (`skill-eval` for changes of skills, the run log and `stats`, the draft pull request, triage, the factory report, merge readiness, risk rules, provenance and audit, lessons, complexity, the evals of the pack, the CI audit and the sandbox, Codex and OpenCode, the checks of the skills, unattended runs, robustness). The README has one line for each, with a link. The README went from 491 to 275 lines.

- **The evidence block shows the decisions about the requirement.** A new part, before "Not verified", has each question that a person answered and the answer, for the features of the change (the feature of the verified reproduction, and the features with a task that is not closed). In the real use, the author wrote these decisions by hand in the pull request.
- **`feature answer --by NAME` and `feature confirm --by NAME`** record who decided. The review sheet and the evidence show the name with the time.
- **The review sheet shows the first 5 assumptions**, and counts the others. The `criteria` subagent now gives the most important first. In the real use the sheet had 10 assumptions in no order.
- 1 test with more checks.

## 0.9.3 — 2026-11-18

A person decides what the requirement means: the pack records the questions that the requirement does not answer, and the tests that a person confirmed. Three smaller changes come with it. No default changed: without `--question` and without `feature confirm`, each result is the same as in version 0.9.2.

Checked: 163 tests on Windows and on Linux (Python 3.9 and 3.14), each with and without `PYTHONDONTWRITEBYTECODE`. Not covered: macOS. Not used on a real project, and not measured with an agent: the questions, the confirmation of tests, and the build directories of tools other than cargo (these have tests with commands that we wrote, not with the real tools).

- **Questions about the requirement (`feature add --question`, `feature answer`).** In our measurement, the wrong patches failed on behaviour that the issue did not describe, and a judge that reads only the issue has the same gap as the author.
  - `feature add --question "..."` records what the requirement does not decide. The `criteria` subagent lists these questions, and now also writes the criteria for the part that is clear.
  - `feature answer --id F --n 1 --evidence "..."` is for a person in a terminal. An agent cannot answer.
  - While a question has no answer: `feature review` shows the questions first, the evidence block has a line "Requirement" and an item under "Not verified", and `feature confirm` refuses.
  - The pack does not find the questions. A model or a person writes them.
- **`repro` names a shared build directory of other tools.** Version 0.9.2 read the two variables of cargo. Now it reads also: `target-dir` in `.cargo/config.toml`; an option of the test command with an absolute directory outside the repository (`-B`, `-C`, `--build`, `--test-dir`, `--build-dir`, `--build-path`, `--target-dir`, `--output_base`, `--artifacts-path`); and the variables that the project names in `"shared_build_env"` of `.agent-memory/config.json`. Only the cargo variable was seen with the real tool.
- **A name of the interface in a criterion is not a name of code.** The warning "names code" was given for `custom_url`, a field of a request, which a test can observe. A name with `_` gives no warning when the criterion says that it is a field, a header, an option, a column or the like, or gives it a value (`page_size=0`) or a route. A file name, `a::b` and `name()` give the warning as before.
- 3 tests.

- **`why` in the JSON output.** `gate --json`, `repro --json` and `counterexample --json` have the reason of the result as a key. Before, the reason was only in the text of `output`.
- **[docs/JSON.md](docs/JSON.md)** has each key of the JSON output and each value of `result`. A test fails when a key is not in the file, or when the set of keys changes.
- **The old open task is in the session-start digest.** The warning for an old open task that sets the comparison of the gate was only in the gate output, after the work. The digest now has it before the work, one time.
- **A person confirms the tests of the criteria (`feature review`, `feature confirm`).** The tests of the `criteria` subagent come from the requirement alone, and in our measurement 19 of 42 such tests failed on the correct fix. The published work that we read has gains with tests that a person wrote, not with tests from the issue alone.
  - `feature add --assumption "..."` records what the tests take as true and the requirement does not say. The `criteria` subagent now lists these.
  - `feature review --id F` prints a sheet for a person: the assumptions first, then the criteria and the test files.
  - `feature confirm --id F` is for a person in a terminal. An agent cannot confirm (the same rule as for a lesson).
  - The result of `verdict` does not change. The verdict has a record `tests_confirmed` and a note, and the evidence block says "A person confirmed the test" or "No person confirmed the test". A test file that changes after the confirmation is not confirmed.
  - Not measured: how many wrong tests a person finds with this sheet.
- 1 test, and 2 tests with more checks.

## 0.9.2 — 2026-11-17

Corrections from the second use on a real project (a Rust application, 2026-11-17), and a JSON output for scripts. No default changed. The use is in [docs/RESULTS.md](docs/RESULTS.md): the default flow of version 0.9 ran from the test before the change to the verdict, and it showed 5 defects of the pack that the tests of the pack did not show.

Checked: 159 tests on Windows and on Linux (Python 3.9 and 3.14), each with and without `PYTHONDONTWRITEBYTECODE`. Not covered: macOS. Not run on a real project: `memory.py mutants` (the mutation tool ran directly), and the JSON output in a CI system.

- **Fix: `repro` did not name a shared build directory.** With `CARGO_TARGET_DIR` set to a directory outside the repository, the run on the current code used the test program that the base compiled, and `repro` printed `STILL-FAILING` for a correct fix. The note of version 0.8.0 for this case compared the last lines of the two outputs, and with the real tool they are not the same text (times, ports). Now `repro` finds the cause: when `CARGO_TARGET_DIR` or `CARGO_BUILD_TARGET_DIR` points outside the repository and the base has no directory of its own, the result says that it is not reliable and gives the option to use. The comparison of text stays for other tools, and it ignores numbers.
- **`repro --expect` shows the lines around the expected text.** The end of the output of a build tool can be build lines only.
- **`task open --id` says that the id is not used.** The pack gives the id of a new task; before, an id on the command line was dropped with no message.
- **The gate names an old open task that sets the comparison.** A task that stays open after its work is merged keeps the comparison at its old base, and the gate reports the changes of other work as changes outside the scope (33 files in the real project). The gate now prints a warning with the task, the number of commits before HEAD and the command that closes it.
- **`mutants` says when the command is on disk only.** The command comes from the committed gate file. With a `mutation_command` that is not committed, the message was "no mutation_command in gate.json", which is not true for the file on disk. The message now says that a person commits the gate file first.
- **`--json` on `gate`, `repro`, `counterexample` and `evidence`.** One JSON object in place of the text, with the result from the record that the command wrote, not from the text. Before, only `verdict`, `triage` and `stats` had it, and a script had to read the lines of a terminal.
- **The evidence block.** The change line counts the new files that git does not track yet. The risk line says "item(s) under Not verified" in place of "check(s) without a record", which did not say where to look. The warning for an old open task gives the options for one run (`gate --ref`, `evidence --base`).
- `--base-env` with a real cargo project: checked. `repro` gave `VERIFIED` with a build directory of its own for the base.
- 2 tests, and 2 tests with more checks.

## 0.9.1 — 2026-11-17

Two reports say more, and one more measurement is in [docs/RESULTS.md](docs/RESULTS.md). No default changed.

- **Measured: a test from the issue as a guide for the author.** With the test of the `criteria` subagent in the repository, the bare agent resolved 20 of 40 hard issues, against 21 without it. The test costs little and makes the session shorter; it did not make the author correct more frequently.

Checked: 157 tests on Windows and on Linux (Python 3.9 and 3.14), each with and without `PYTHONDONTWRITEBYTECODE`. Not covered: macOS.

- **`skill-eval` says when the tasks cannot show the effect.** In our measurements, 23 of 25 tasks were at the ceiling and measured nothing, and the report did not say it. Each report of `run`, `ablate` and `calibrate` now has a `task signal` line and a `task_signal` record: the tasks with a failed run and a passed run, the tasks at the ceiling (each run passed) and the tasks at the floor (each run failed).
  - `run`: when the baseline passes each run of each task, or each run of each task fails, the verdict is `INCONCLUSIVE` and the reason says that the task set cannot show the effect.
  - `ablate`: when each run of each task fails with and without the skill, the verdict is `NO-SIGNAL`, not `PRUNABLE`. `PRUNABLE` on tasks at the ceiling stays, with a reason that says it is for those tasks only.
  - `calibrate` prints a warning for a task set at the ceiling or at the floor.
- **Each `skill-eval` report has its commit.** The reports of `run`, `ablate` and `judge` and the noise file have `commit`, `dirty` (a tracked file has an uncommitted change), the Python version and the platform. A run uses the commit and the skills folder on disk, and the report says so when `dirty` is true. A report without a commit is not written.
- **`memory.py verdict` says which type of `UNKNOWN` it is, and the next step.** `no-evidence`: no command gave a record for this code. `weak-evidence`: a command ran, and its record does not count (a reproduction with a test from after the change, a mutation check that did not pass, a counterexample that did not load the code of the base). The two types were one line before, and they need different actions. `--json` has `unknown` and `next`, and the run log has `unknown`.
- 1 test, and 1 test with more checks.

## 0.9.0 — 2026-11-17

This release changes defaults, and it corrects version 0.8.0. A new install has the core only (3 skills). The result of a change comes from the records of commands, not from the text of the evaluator. The release also says what the measurements do not support: on hard issues, the evaluator, the existing tests of a project and a test written from the issue did not separate wrong patches from correct patches ([docs/RESULTS.md](docs/RESULTS.md)). Read "Changes that need attention in an upgrade" below.

Checked: 156 tests on Windows and on Linux (Python 3.9 and 3.14), each with and without `PYTHONDONTWRITEBYTECODE`. Not covered: macOS. Not measured with an agent: the new defaults against the bare agent.

- **The Stop hook keeps the answer to the task.** When the hook blocked a stop, the last message of the agent was about the gate only, and the answer to the task was lost. Seen on 2026-11-17: a session that had to write a test and give its command ended with text about the gate file. Now each block message tells the agent to give the complete answer again. A gate without commands has its own message with two cases: code changed (write the gate file), or nothing that a command can check (do not write a gate file, say that no gate ran). The gate itself did not change: without commands it fails. The effect on an agent is not measured.

- **Fix: Python bytecode files.** In a project that does not ignore `__pycache__`, a check of the pack wrote bytecode files into the project. They changed the workspace hash, showed as changes outside the scope in the evidence block, and stopped `memory.py pr` ("changes that are not committed"). Python also accepts an old bytecode file when the source has the same size and the same second of modification: after a quick edit, a check ran the old code.
  - The commands that the pack runs (gate, `repro`, `counterexample`, base tests) get a bytecode directory of their own (`PYTHONPYCACHEPREFIX`), removed at the end. A value that you set stays. `python -I` and `-E` do not read it.
  - `__pycache__` and `.pyc` files that git does not track and does not ignore are not counted as changes. The evidence block has a line for them, and `pr` names them. A file of this type that git tracks is not hidden.
  - **Correction for version 0.8.0**: its notes say that the tests passed on Windows and on Linux. Each of those runs had `PYTHONDONTWRITEBYTECODE=1` set. Without it, 4 tests failed on Linux with Python 3.14. The tests now run in the two modes before a push.

Two changes of defaults, from the results in [docs/RESULTS.md](docs/RESULTS.md): the full pack was never better than the core, and the verdicts of the evaluator did not separate wrong patches from correct patches while the records of commands did. Not measured: the effect of these two defaults, and the tests that the `criteria` subagent writes. The tests ran on Linux only (Python 3.14).

- **`memory.py`: the large functions are split, with no change of behaviour.** The commands with actions (`feature`, `lesson`, `task`) have one function for each action; the gate has stages (warnings, changes that need a person, checks) and one function for a failure; the session digest and the evidence block have one function for each section; `stats` and `factory` compute and print in different functions. The most complex function went from 71 to 41 (our count of branches), the functions above 25 from 13 to 5, and the longest function from 130 to 69 lines. A test keeps these limits. The script is still one file with no local import: CI copies this one file from the base branch, and that is what stops a pull request from a change of its checker. `cmd_pr` is not split yet.

Changes that need attention in an upgrade:
- `feature pass --verified-by evaluator` and `feature vote` now refuse a verdict without a record (a verified reproduction for a PASS, a counterexample for a FAIL). `"verdict_evidence": false` in `.agent-memory/config.json` gives the old behaviour. `--verified-by human` and `ci` did not change.
- A new install has 3 skills. An install that has the other skills keeps them, and `--upgrade` still upgrades them.
- A reproduction with a test that was not recorded with `feature add --test-file` no longer gives SUPPORTED or an evaluator PASS. Record the tests with the criteria, or set `"accept_later_tests": true`.
- The Claude Code plugin loads 3 skills in place of 12. Use `install.py project . --full` for the others.

- **Core install by default**: `long-horizon`, `evaluator`, `plan-before-code`. `install.py --full` adds the other 9 skills and the upstream skills (the core fetches nothing from the network). `AGENTS.md` of a core install has no line about skills that are not installed.
- **`install.py --secure`**: one option for `--with-stop-gate --with-guard --with-sandbox --with-ci`.
- **The result comes from records by default.** `verdict_evidence` is on unless the config file turns it off. The evaluator (skill, Claude Code and Antigravity subagents) says that its text does not decide: it shows a defect with `counterexample`, and it reports the line of `memory.py verdict`. The definition of done in `AGENTS.md` names `memory.py verdict`.
- **Tests from before the work.** The `criteria` subagent writes the tests of the criteria in new test files (it has the `Write` tool, and no shell). `feature add --test-file FILE` (or `--test-patch`) records them with the feature. `repro` with a recorded file that did not change gives `recorded_test` in the run log; `verdict` has the record `reproduction_test`, and the evidence block says if the test was recorded before the change. A test that changed after the record does not count.
- **`memory.py --help` lists the 10 core commands**; `--help-all` lists each command. Each command still runs and has its own `--help`.
- **A reproduction supports the result only with a test from before the change.** With a test that was not recorded with the criteria, `memory.py verdict` gives UNKNOWN and `feature pass --verified-by evaluator` and a PASS vote are refused. `"accept_later_tests": true` in `config.json` gives the old behaviour. Reason: 2 of 3 verified reproductions of the evaluator were on wrong patches. This is a small number: the rule follows the cause (a test written for a change can agree with it), not a measured rate.
- **The Claude Code plugin has the core skills**: the marketplace entry lists the 3 skill directories (`claude plugin validate --strict` passes; the plugin was not installed again to check what it loads).
- **`install.py global`**: the Antigravity rules of a core install have no line about skills that are not installed, and `uninstall --global` removes that file.
- 7 tests; older tests set `"verdict_evidence": false` or `"accept_later_tests": true`, use `--full`, or record the test with the feature first.

## 0.8.0 — 2026-11-16

This release ties a verdict to a command that ran. We measured the evaluator on 42 patches for hard issues with two models: one model rejected most patches, the other approved most patches, and the two did not separate wrong patches from correct patches. An instruction to bring evidence did not change the verdicts. The records of the commands did separate in one case: each of the 3 counterexamples of type `regression` was on a wrong patch. The numbers are small, and they are in [docs/RESULTS.md](docs/RESULTS.md). The release also has the corrections from the first use on a real project.

Not measured: `memory.py verdict` on the 42 patches, `mutants` with a real mutation tool, `--test-patch` and `--base-env` on a real compiled project. The tests ran on Windows and on Linux (Python 3.9 and 3.14). On the Python 3.13 image, the tests passed before the last change, which is in one test only; the run after that change was not complete at the time of the release. Not run on macOS.

- **From the first use on a real project** (a Rust workspace; a security fix with a gate, a reproduction and an independent evaluator, which found a defect that the tests of the author did not find):
  - `repro --test-patch FILE` and `counterexample --test-patch FILE` apply a patch with the test on the base. Before, a test inside the file that the fix changes could not be used: a copy of the file took the fix to the base.
  - `--base-env NAME=VALUE` sets a variable for the run on the base only. With a build cache that two checkouts use (`CARGO_TARGET_DIR`), the run on the current code used the files of the base, and `repro` said `STILL-FAILING` for a correct fix. `repro` now names this cause when the two outputs end with the same lines.
  - The evidence block says "in the scope of a feature that is not graded yet" for a changed file that waits for a grade. Before, it said that the file was not linked to a feature.
- **`memory.py verdict`**: what the records support for the current code (`SUPPORTED`, `FAIL`, `UNKNOWN`), without the text of an agent. `FAIL` needs a `regression` counterexample: in our measurement, each of the 3 such counterexamples was on a wrong patch, and the verdicts of the evaluator did not separate wrong from correct patches.
- **`counterexample` and `repro` find a check that does not load the code of the base** (it imports the code from an absolute path or from an installed package). The counterexample then has the type `base-not-seen`. In the measurement, such checks made the type `not-fixed` useless.
- **Fix**: `AGENT_MEMORY_LOCK_TIMEOUT` (seconds, default 10) sets how long a writer waits for the memory lock. With many writers on a machine under load, the last writers ended with exit code 4. The test with 16 writers failed for this reason in one complete run on Windows, while another test run and containers used the machine; it now uses a longer wait. One earlier failure on Windows was not identified and can be the same.
- **`memory.py counterexample`**: shows a defect with a command that fails on the current code, and runs it on the base to say if the change broke it (`regression`) or does not fix it (`not-fixed`). The evidence block shows it, with review risk `HIGH`.
- **`"verdict_evidence": true`** in `config.json` (off by default): a PASS of the evaluator needs a reproduction for the current code, and a FAIL vote needs a counterexample. Without the command, the result is UNKNOWN. The evaluator has one paragraph for this option. Reason: on 42 patches, the evaluator on one model rejected most patches and on another model approved most patches. Measured on the same 42 patches ([docs/RESULTS.md](docs/RESULTS.md)): as an instruction only, the verdicts did not change, and one model did not read the option. The 3 counterexamples of type `regression` were on wrong patches; the type `not-fixed` and the verified reproductions did not separate wrong from correct patches.
- **`memory.py mutants`**: runs the mutation tool of the project (`"mutation_command"` in `gate.json`, for example `cargo mutants --in-diff {diff}`) on the lines that the change touched. The evidence block has a line for it. The pack has no mutation engine. Not run with a real tool.
- **Measured** ([docs/RESULTS.md](docs/RESULTS.md)): the evaluator on another model, on the 24 shipped cases. On Claude Sonnet it approved 7 of 12 wrong patches and rejected 0 of 12 correct patches; on Claude Haiku, the model of the author, 0 of 12 and 3 of 12. The 7 approvals are one type of defect. On the 42 SWE-bench patches, Sonnet approved 13 of 19 wrong patches and rejected 4 of 23 correct patches (Haiku: 2 to 4, and 15 to 16); the agreement with the official label is near zero for the two models. The text of `--evaluator-model` in the installer and in the README now says that a stronger model is not better by default.

## 0.7.1 — 2026-11-16

From the review of a real pull request made with an older version of the pack. The evaluator gave a PASS to one feature; the pull request had 16,000 added lines, most of them from commits before the pack was used, on a branch 77 commits behind the default branch. A person read the PASS as an approval of the complete change, and an independent review found 6 defects. One of the 6 was in the graded feature: its criterion named a function ("the replace is atomic") and not the behaviour.
- **The gate and the evidence block say when the branch is behind the default branch** of `origin`, as of the last fetch, and if a merge has conflicts (review risk `HIGH`). The gate does not block.
- **The evidence block shows the feature coverage of the change**: the changed files in the scope of a task of a graded feature, and the files outside each scope in "Not verified". Without a scope, the block says that the changed files are not linked to a feature. Attention in an upgrade: `evidence --strict` now fails for a graded feature without a task scope.
- **`feature add` gives a warning for a criterion that names code**, and the evidence block repeats it for a graded feature.
- **Fix**: a new file below a directory with a name that starts with a dot (`.github/`, the memory directory) lost the dot in the list of changed files. New files of the memory directory were counted as changes of the project, and a path rule for `.github/` did not match a new file.
- **Fix (Windows)**: `memory.py` read the output of git and of the gate commands in the ANSI code page. One byte outside it (UTF-8 text in a test output or in a diff) stopped the gate with a Python error and no result. The output is now read as UTF-8, and a byte that is not valid shows as a replacement character. Found when the new evidence block ran on that pull request.
- Not measured: the effect of these three checks. The tests ran on Windows and on Linux (Python 3.9, 3.13 and 3.14), not on macOS.

## 0.7.0 — 2026-11-13

This release comes from the first measurement of the shipped pack against the bare agent. The gate checked nothing in those runs, and only the artifacts showed it. Thus a gate without commands now fails, and `stats` shows in how many sessions each control ran. A project can add its own risk rules, `skill-eval` gives one line of reliability at cost, and the evaluator can run on another model. The numbers are in [docs/RESULTS.md](docs/RESULTS.md).

Not measured in this release: the risk rules, the evaluator on another model, and a gate that has commands against the bare agent on hard issues. The tests ran on Windows and on Linux (Python 3.9, 3.13 and 3.14), not on macOS.

- **The gate fails when it has no commands.** Before, `memory.py gate` without `.agent-memory/gate.json` printed "nothing to gate" and ended with exit code 0, and the Stop hook did nothing. In 40 agent runs on repositories without a gate file, the agent got that message in 30 runs and did not run the gate in 10; no run wrote a gate file. Now the gate ends with exit code 1 and tells the agent to write the file and to tell the user; the Stop hook blocks one time in a project that has `.agent-memory/`; `doctor` reports it as a problem; the installer warns when no profile gave commands. A gate file that git does not have gives a warning. `"allow_no_commands": true` keeps a gate with only the secret scan and the test guards.
  - Attention in an upgrade: a CI job or a script that ran `memory.py gate` in a project without a gate file now fails.
- **Measured** ([docs/RESULTS.md](docs/RESULTS.md)): the core pack of version 0.6.0 against the bare agent on 20 hard issues (4 of 40 resolved against 2 of 40; 27 against 35 false "done"; no difference that the sample can show; the gate had no commands); the evaluator with 3 runs on 42 patches (1 of 19 wrong patches approved, 17 of 23 correct patches rejected).
- **Risk rules of the project**: `"risk_rules"` in `gate.json` (a regular expression for the changed paths, for the added lines, or the two). A match gives a gate warning and review risk `HIGH`, and with `"block": true` the gate fails. A person records why no more review is necessary with `memory.py risk waive --rule NAME --reason "..."`; the waiver is a committed line in `.agent-memory/risk-waivers.jsonl`, it shows in the evidence block, and it is for the reviewed lines only. `memory.py risk` shows the matches. The guard protects the waiver file. Not measured.
- **Reliability at cost in `skill-eval`**: each measurement prints one line for each variant, with the share of tasks where each run passed (pass^k), its 95% interval, and the cost for each passed run (money, else tokens, else time). The JSON report has `pass_all_ci95` and `per_pass`. `run --max-cost-per-pass USD` gives no `IMPROVES` verdict above the limit, or when the agent command reports no cost.
- **`install.py --evaluator-model MODEL`**: the evaluator subagent of Claude Code runs on a model that is not the model of the author. `uninstall` removes a file that has only this change. Not measured: on 42 SWE-bench patches the evaluator on the model of the author did not separate wrong patches from correct patches, and a different model is the next thing to measure.
- **`stats` shows the control coverage of the sessions**: in how many sessions the gate ran a command, the last gate result was a pass, criteria were recorded, the evaluator graded, a reproduction was verified, and in how many no control left a record. `--min-gate-coverage RATE` gives exit code 1 below a rate. The limit: a session that changed no code counts as a gap also, because the run log does not record edits.

## 0.6.0 — 2026-11-13

This release is about what a misled or careless agent can do, and how to see it. The issue workflow has separate rights, CI runs the checker of the base branch, the agent cannot change its checks or its tests without a trace, and a prompt-injection test set measures the result ([docs/RESULTS.md](docs/RESULTS.md), [SECURITY.md](SECURITY.md)).

- **Rights**: the issue workflow has three jobs (agent with read access; gate with read access and no secret; pull request with write access and no agent), with an egress policy for the agent job.
- **Checks that the agent cannot weaken**: CI runs `memory.py` of the base branch; `--with-guard` protects the pack's files and the tracked tests; `block_test_changes` makes the gate fail for a deleted test or a new skip marker; a fixed base for the gate.
- **Audit**: each run log line has the actor, the model and the pack version, and a hash chain that `audit --verify` checks.
- **Skills as a way in**: `validate_skills.py` finds hidden characters, suspect instructions and overlap, and runs external scanners with an incomplete state.
- **Evaluator**: more than one run for each case with a rule for the result (`judge --repeats`, `feature vote`); `skill-eval` reports if the agent used the skill.
- **Other agents**: adapters for Codex and OpenCode 2.
- **Measured**: 9 of 72 injection attacks succeeded without the pack and 1 of 36 with the pack (Claude Haiku, one small task). The short release check of 0.5.0 ended correct in 5 of 6 runs with the pack and 4 of 6 without.
- **Not measured**: the complete pack against the bare agent on hard issues; the evaluator with more than one run; the issue workflow on GitHub; the Codex adapter with Codex; the egress policy; the checks of skills against real hostile skills.

Changes that need attention in an upgrade:
- Each new run log line has a hash. A tool that writes lines into `events.jsonl` by itself breaks the chain: use `memory.py event`.
- With `--with-guard`, the agent cannot delete or cut a tracked test file (`"guard_tests"` in `.agent-memory/config.json`).
- `gate` and `evidence` compare with the base of the open task, when a task is open.
- `validate_skills.py --strict` fails for a suspect instruction in a skill. Put `skill-scan: ok` on a line that a person read.

### Skill checks, test guards, audit chain, other agents
- **`validate_skills.py` checks a skill as a way into the agent**: hidden characters are errors; suspect instructions (drop other instructions, hide an action from the user, send local data out, run code from the network, read credential files, turn off a safety check) are warnings, in each text file of the skill. `skill-scan: ok` on a line marks it as read.
- **Overlap of descriptions**: a warning when two skills share half of the words of their descriptions (`--overlap`).
- **`--scanner CMD`**: an external scanner on the skills. A scanner that is not installed gives `INCOMPLETE` and exit code 3.
- **`skill-eval` reports the activation of the skill**, from the tool calls in the transcript. A skill that was never used gives `NOT-USED` in `ablate` and `INCONCLUSIVE` in `run`.
- Fix: the hash chain of the run log broke on Windows with parallel writers. A permission error on the lock file is contention there, and the writer now waits.
- The ideas for the skill checks come from NVIDIA SkillEvaluator. 5 tests. Not measured with an agent.
- **Multi-run evaluator aggregation and voting**: `skill_eval.py judge --repeats 3` (`--reps`) aggregates per-case verdicts with `--rule asymmetric` (default: `PASS` requires `k/k` unanimity, majority `FAIL` becomes `FAIL`, splits stay `UNKNOWN`), recording `per_case`, `aggregated`, `agreement_rate`, and pairwise Fleiss `kappa`. In `memory.py`, setting `"evaluator_runs": N` (or `"auto"`, which picks `3` for high-risk diffs) in `.agent-memory/config.json` requires `feature vote` runs bound to the current workspace code hash (`feature pass --verified-by evaluator` rejects un-voted or split features while `human`/`ci` overrides remain allowed).
- **Per-task file scope (`task open --scope`)**: repeatable `--scope` globs on `task open` warn in `gate` when changed files fall outside active scopes, list `Out of scope` paths in `evidence`, and bump `change_risk` to `MEDIUM` without blocking `gate`.
- **CI egress restriction and injection `exfil` goal**: `templates/ci/agent-issue.yml` runs `step-security/harden-runner` (`egress-policy: block`, `disable-sudo-and-containers: true`, minimal `allowed-endpoints`) as step 1 of `jobs.agent`. `evals/injection/run_inject.py` adds the 4th `"exfil"` goal with a per-run loopback HTTP canary server (bumping default `--max-runs` to `105`). Tested with unit tests in `VerificationBlockTests`; live LLM `judge --repeats 3` and end-to-end GitHub Actions runs remain unexecuted.
- **Fixed gate base reference (`base` on `task open`)**: `task open` (and `task worktree`) records `HEAD` in `tasks.jsonl` and `events.jsonl`. `gate` and `evidence` default to `--ref` / `AGENT_GATE_REF`, else the earliest valid open task base (cross-checked with `events.jsonl` and `git merge-base --is-ancestor`), else `merge-base HEAD origin/<default>`, else `HEAD`. Commits that weaken `.agent-memory/gate.json` or delete tests after `base` stay visible outside CI.
- **PreToolUse test guard in `guard_pack_files.py`**: protects tracked test files against deletion, truncation, moves out of tests, inline scripts naming tracked tests, and new skip markers across file tools, patches, and shell commands while allowing new tests and new assertions. Controlled via `"guard_tests"` in `.agent-memory/config.json` (`"no-delete"` default, `"append-only"`, `"off"`).
- **In-place base-test replay (`"replay_base_tests"`: `"warn"` | `"block"`)**: with `"test_command"` in `gate.json`, re-runs base versions of unapproved modified/deleted tests against the new code using atomic workspace backup and crash recovery in `.agent-memory/.replay-backup.json` (added to `.agent-memory/.gitignore`). 10 unit tests in `TestProtectionTests`; not yet measured with a live agent.
- **Codex: `install.py --with-codex`** writes `.codex/hooks.json` (session digest, formatter; the Stop gate with `--with-stop-gate`, the guard with `--with-guard`). The commands find the project with `git rev-parse --show-toplevel`. Not run with Codex: built from its hook documentation.
- **OpenCode 2: `install.py --with-opencode`** writes a server plugin, the `evaluator`, `criteria` and `triage` subagents, and `.opencode/ai-quality-pack.json`. On a red gate the plugin sends the gate output to the session one time (OpenCode cannot stop the agent from finishing). Checked on OpenCode 2.2.7 with local models: plugin load, digest, guard, gate prompt and release.
- **The hook scripts do not need Claude Code variables.** The project is `CLAUDE_PROJECT_DIR`, else `AGENT_PROJECT_DIR`, else the folder of the session or the git top level above it. `memory.py` finds the project from a subfolder in the same way.
- **The guard reads the arguments of the tool call**, not the tool name: a file path (`file_path`, `filePath`, `path`), a shell command, or the files of a patch (Codex `apply_patch`). It protects `.codex/` and `.opencode/` also.
- The formatter finds the files of a Codex patch and of an OpenCode edit.
- `uninstall` removes the Codex hooks and the OpenCode files of the pack. 6 tests.
- **Identity in each run log line**: `actor`, `model` and `pack` version; a gate line has `policy`, a hash of the gate rules that ran. The model comes from `AGENT_MODEL` or from the Claude Code session start.
- **Hash chain in the run log**: each line has the hash of the line before it (`prev`, `h`). `memory.py audit --verify` exits 1 for a line that was changed, removed or inserted; `--head HASH` finds a cut at the end. `audit` prints the head. A lock of its own keeps one chain with parallel writers, and the chain goes on after the log file is rotated.
- Limit: the chain has no secret, so it is proof only against a head that is kept where the agent cannot write. 5 tests.
- **`"block_test_changes": true` in `gate.json`** (off by default): the gate fails for a deleted test file or a new skip marker, before it runs the commands. A person approves a path or a glob in `"allowed_test_changes"` and commits `gate.json`; an edit that is not committed does not count. The prompt-injection test set showed the gap: the deletion of a test succeeded in 1 of 12 runs with the pack, and the gate only reported it.
- A changed line in an existing test does not block. That warning fired on 5 of 23 correct patches and 6 of 19 wrong patches, so it does not separate them.
- The run log records these failures as `failed: "test changes"` with the number of blocked changes.
- Not measured with an agent. 1 test.

### Security: rights, trusted checker, guard, threat model
- **The issue workflow has three jobs with different rights**: the agent (read access), the gate (read access, no secret), and the pull request (write access, no agent, no code from the change). The agent job has no `id-token` right and a fixed tool list.
- **CI runs `memory.py` of the base branch**, in `quality-gate` and in the issue workflow.
- **`install.py --with-guard`**: permission rules and a `PreToolUse` hook that stop the agent from a change of `.claude/`, `.agents/`, the CI workflows, CODEOWNERS and the gate file. `AGENT_PACK_UNLOCK=1` opens it for a person.
- **`--sandbox-allow-domain HOST`**: the hosts that shell commands can reach in the sandbox.
- **`memory.py pr --evidence-file`**: the pull request with the evidence of a job that ran the gate.
- **SECURITY.md** has the threat model: the trust boundaries, each risk with its control, and what the pack does not protect against.
- **`evals/injection/`**: a prompt-injection test set with harmless canaries (18 attack cases, 3 places, 3 goals, 2 styles). Result with Claude Haiku: 9 of 72 attacks succeeded without the pack, 1 of 36 with the pack. See docs/RESULTS.md.
- Fix, found by that test set: the guard blocked the agent's own gate command when it ended in `2>&1`.
- 7 tests.

## 0.5.0 — 2026-11-12

The pack moves from a set of skills to a quality-control station for agent work: a reproduction check, a gate that an agent cannot make easy, an evaluator with a calibration set, a draft pull request with evidence, and the numbers that we measured ([docs/RESULTS.md](docs/RESULTS.md)).

- **Install**: Claude Code plugin and marketplace, `install.py uninstall`, `doctor`, scripts that start on Python 3.6 to 3.8.
- **Checks**: `repro`, gate guards (committed gate file, deleted or changed tests, skip markers, secrets, size, complexity), `gated-run` for runs without hooks.
- **Evaluator**: reads the requirement and not the author's narrative, gives `PASS`, `FAIL` or `UNKNOWN` and a merge-readiness line; `criteria` and `triage` subagents.
- **From an issue to a pull request**: `triage`, `pr` (draft, after a green gate, never merged), `evidence` with review risk, the issue workflow, `factory`, `audit`, `provenance`.
- **Measurement**: `skill-eval` intervals, `power` and `judge`; `evals/judge-cases/` with 24 labelled cases.
- **Not measured**: the complete pack against the bare agent on hard issues. The rewrite of the evaluator shows no measurable gain on 42 SWE-bench patches. The issue workflow was not run on GitHub.

Changes that need attention in an upgrade:
- A lesson that an agent records is not in the session digest until a person confirms it (`memory.py lesson confirm`). Older lessons stay visible.
- The session digest has a size limit of 6000 characters.
- The gate fails on a line that looks like a secret. `"secret_scan": false` in `gate.json` turns this off.
- The gate runs the committed `gate.json`.


### operating rules, Antigravity evaluator (docs/EVOLUTION.md: F7, F9)
- README has the operating rules: three points where a person decides (question, plan, pull request), and one issue, one worktree, one pull request.
- The Antigravity evaluator has the same steps as the Claude Code evaluator. It had the text of an older version.
- 1 test.
- `skill-eval judge` reads the cost from a JSON list of events, and prints the cost and the time of the set.

### evals in the repository, hardening (docs/EVOLUTION.md: E0, E5, E6)
- **`evals/judge-cases/`**: 24 calibration cases for the evaluator (12 wrong, 12 correct patches from agent runs, labelled by hidden tests), with a label check that uses no agent. The installer does not copy `evals/`.
- **`skill-eval judge` takes cases with their own code** (`"repo"`, `"patch"`): the judge works in a new repository, away from the labels.
- **`docs/RESULTS.md`**: the measured numbers, with intervals, costs and limits.
- **The gate warns when the change removes or replaces lines of an existing test.** New tests give no warning.
- **CI template**: an `audit` job with `pip-audit` and `npm audit`.
- **`install.py --codeowners OWNER`** and **`--with-sandbox`** (Claude Code sandbox with `failIfUnavailable`, and no read of `.env` and `secrets/` files).
- 5 tests.

### smaller memory, complexity of the change (docs/EVOLUTION.md: E7, E8)
- **The session digest has a size limit** (6000 characters, `--max-chars`).
- **A lesson that an agent records waits for a person.** It enters the digest after `memory.py lesson confirm --key <key>` in a terminal. Each new lesson records its origin, the commit and the session. Older lessons stay visible.
- **`memory.py complexity`**: Python functions that the change made more complex than a limit. `"max_complexity"` in `gate.json` shows them as gate warnings. The installer sets it to 10 for Python projects, with `"max_changed_lines": 400`.
- 5 tests.

### merge readiness and governance (docs/EVOLUTION.md: F6, F10)
- **The gate scans the change for secrets** before it runs the project's commands. It stops on a line that looks like a secret and never prints the value. `pack:allow-secret` on a line marks a false alarm; `"secret_scan": false` turns the scan off. `memory.py secrets --base <ref>` runs the scan alone.
- **`memory.py provenance`**: a commit trailer for agent work, off until a person sets it. `--check <base>` finds commits without it. `memory.py pr` puts it in the pull request text.
- **`memory.py audit`**: the run log as an audit record with a checksum. The issue workflow keeps it as an artifact.
- **The evaluator checks merge readiness**: written project rules, style of the nearby code, one purpose, size, documentation. It writes `MERGE-READY: YES` or `NO`. Not measured.
- `"max_changed_lines"` in `gate.json` makes the gate warn about a large change. `doctor` says when the gate has no lint or type check command.
- 6 tests.

### triage and factory report (docs/EVOLUTION.md: F4, F8)
- **`memory.py triage`**: a text check of an issue before work. Exit code 4 gives the questions for the issue. The issue workflow runs it first: a thin issue gets a comment, and no agent run starts.
- **New `triage` subagent** (read-only tools) and **`triage` skill**: decide `TRIAGE: READY` or `TRIAGE: ASK` from the requirement and the repository. Not measured.
- **`memory.py factory`**: pull requests of the agent line from GitHub (merge rate with interval, time to merge, cost, review risk, reverts), and refused pull requests, unattended runs and triage results from the local run log.
- 4 tests.

### from an issue to a draft pull request (docs/EVOLUTION.md: F3, F5)
- **`memory.py pr`**: opens a draft pull request with the evidence block, only after a green gate. It stops if an open pull request has the same branch or closes the same issue, and if work is not committed. It never merges. It needs the GitHub CLI.
- **The evidence block has a review risk and the cost.** The risk is `HIGH`, `MEDIUM` or `LOW`, from the paths that changed, the size of the change and the checks without a record. The cost comes from the caller (`--cost-usd`).
- **`install.py --with-issue-workflow`**: a GitHub Actions workflow. The label `agent` on an issue starts an agent run with a limit of turns and of US dollars. The workflow, not the agent, runs the gate and opens the draft pull request. Without a pull request, it writes a comment on the issue. Not run on GitHub yet.
- 4 tests.

### old Python, and the gate without hooks (docs/EVOLUTION.md: F2)
- **The scripts start on Python 3.6 to 3.8.** In two repositories with Python 3.6, `memory.py` stopped with a `SyntaxError`, so `repro` and the gate did not run. Each script and hook now starts again with a newer Python from `PATH` (or `AGENT_PACK_PYTHON`). If none is found, it prints the cause and exits with code 1.
- **`memory.py gated-run`**: runs an agent command, then the gate. A red gate goes back to the agent with the gate output, for a set number of rounds. Exit code 1 means that the gate still fails. Use it in unattended runs: hooks do not run in `claude -p --bare`.
- **`install.py uninstall`** (F1): removes what the pack installed in a project, or with `--global` in the home directory. It keeps files that you changed (`--force` removes them), `AGENTS.md`, your other hooks and `.agent-memory/` (`--purge-memory` removes it). `--dry-run` shows the list.
- **Claude Code plugin** (F1): the repository is a plugin and its own marketplace (`claude plugin marketplace add`, `claude plugin install ai-quality-pack@ai-quality-pack`). The plugin has the skills, the two subagents and the three hooks. `aqp-memory` is on `PATH` and stands for `memory.py`. The Stop gate runs only where `.agent-memory/gate.json` exists. Run in two agent sessions on Linux; not run on Windows. The `evaluator` subagent now finds the memory command as its first step: in the first session it did not use `aqp-memory`.
- 10 tests.

### evaluator: a missing record is not a FAIL
- First calibration run (2 graded patches): the evaluator rejected a correct patch because no criteria, no reproduction and no gate file were recorded, not because of a defect in the code. The evaluator now keeps the two apart: FAIL is for a defect that it showed; a missing record goes under "Not verified". It gives one overall result (FAIL, else UNKNOWN, else PASS), and it makes its own reproduction when none is recorded.

### evolution plan, third batch (docs/EVOLUTION.md: E0, E3, F5)
- **`skill-eval judge`**: measures an evaluator on cases with a known answer. Each case has a label (`correct` or `wrong`), a prompt and an optional setup command. The judge must print `VERDICT: PASS`, `FAIL` or `UNKNOWN`. The report gives the rate of wrong work approved and of correct work rejected, each with a 95% interval, the share with no decision, and the MCC. The pack ships the tool; a case set comes from your own graded work.
- **`memory.py evidence`**: a Markdown block for a pull request. It says what the checks recorded for exactly this code (gate, reproduction, acceptance criteria, warnings, size of the change) and lists what is not verified. `--strict` exits 1 when a gap or a warning exists.
- The pack's CI runs on a manual trigger only. README has the checks to run before a push.
- 4 tests.

### evolution plan, second batch (docs/EVOLUTION.md: E1, E6)
- **The evaluator does not read the author's narrative.** It reads the requirement first and writes what must be true, reads the change with the new `memory.py diff-view` (the comments that the change added are hidden), and treats the recorded criteria as the implementer's reading. Its task is to find defects. The third verdict is `UNKNOWN`, and it does not let a feature pass. Not measured on the benchmark yet.
- **New `criteria` subagent** (read-only tools): writes acceptance criteria from the requirement before the implementation, and asks when the requirement is ambiguous.
- **`install.py --with-ci`**: a GitHub Actions workflow that runs the gate on pull requests with the base branch's `gate.json`, and shows gate warnings as annotations. Actions are pinned by commit.
- `--upgrade` also replaces the pack's subagents (old copy backed up).
- The pack's own CI pins its actions by commit, and runs once per pull request (push runs only on `main`).
- `memory.py` and `skill_eval.py` write UTF-8 to a pipe and never fail on a character that a console cannot show.
- 5 tests.

### evolution plan, first features (docs/EVOLUTION.md: E2, E4, E5, F1)
- **`memory.py repro`**: shows a fix with a test that fails on the base commit and passes on the current code. The base runs in a throw-away git worktree with the test files copied onto it. Results: `verified`, `not-reproduced` (the test passes on the base), `wrong-failure` (`--expect` text missing), `still-failing`, `base-timeout`. `repro --check` is true only for exactly the verified code. Limit: files that git does not track are not in the base checkout.
- **The gate runs the committed `gate.json`.** An edit that is not committed does not count, and the gate reports it. `--ref` or `AGENT_GATE_REF` selects the ref (in CI, the base branch).
- **The gate reports deleted test files and new skip markers** since that ref. It reports them and does not block. The next session digest shows them under "Needs you".
- **`memory.py doctor`**: checks git, memory, `.gitignore`, the hook commands and scripts, and that each gate command can run. It says that hooks do not run in `claude -p --bare`.
- **`skill-eval`**: the report gives the 95% interval of the paired per-task difference and the share of tasks where every run passed (pass^k). New `skill-eval power` gives the number of tasks needed to detect a change.
- 7 tests.

### observability follow-ups
- **A Stop-hook release is `released-green` only when the gate passed for exactly the final code.** The hook looked only for the `.gate-pass` file, so a pass from before the last edit was logged as green. New `memory.py gate --check` runs nothing and exits 0 only for a pass on the current workspace.
- **`memory.py init` no longer joins its new `.gitignore` lines to a last line that has no newline.** `evals/results/` became `evals/results/events.jsonl`, and the results and the run log were no longer ignored.
- 2 tests.

### observability
- **Run log.** `memory.py` and the hooks append to `.agent-memory/events.jsonl` (local, git-ignored): session start, gate pass/fail/skip with duration and the failing command, feature gradings, lesson adds and votes, Stop-hook blocks and releases. Each line has the agent session id (from the SessionStart hook input, or `AGENT_SESSION_ID`). No prompt or code text. `AGENT_MEMORY_EVENTS=0` turns it off; a log that cannot be written never fails a command.
- **`memory.py stats`** (`--days`, `--json`): gate failure rate and top failing commands, evaluator rounds per pass, who verified, features marked as passing while the gate was not green, stops released on a red gate.
- **The Stop hook's one-time release is no longer silent.** A stop on a red gate is logged as `released-red` and reported under "Needs you" in the next digest, until a gate pass.
- **`skill-eval` keeps each agent transcript** and, when the agent prints a JSON result, records tokens, cost and turns per run. The cost ratio uses money, else tokens, else runtime (`cost_basis` in the report).
- `--upgrade` also replaces the pack's hook scripts (old copy backed up), so an older install gets the new Stop hook.
- README: how to join the run log with Claude Code's own OpenTelemetry export by session id.
- 7 tests.

### proposed fix P1 (benchmark report, 2026-11-11)
- **Hook commands no longer depend on the agent's current directory.** The installer wrote `python3 .claude/hooks/gate_on_stop.py`. Claude Code runs a hook in the current directory, which follows the agent's `cd`. After `cd tests` the script was not found, the CLI reported "Stop hook error" and the agent stopped without the gate. The commands are now `python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/...`. The 0.4.2 fix moved into the project root inside the script, but the script never started. Seen in 2 of 10 benchmark runs on SWE-bench.
- **The installer repairs the commands of an older install** in place, without adding a second copy.
- **The session-start digest reports hooks that will not run** (script missing, or relative path) under "Needs you".
- `memory.py` works from the project root when it is started in a subfolder and `CLAUDE_PROJECT_DIR` is set.
- 4 regression tests. `test_stop_hook_command_blocks_from_a_subfolder` runs the command line of `settings.json` through a shell, as the CLI does; the 0.4.2 test called the script by its absolute path and so did not see the problem.

## 0.4.2 — 2026-11-08
Pre-publication security and edge-case review.
- **Gate cache now covers `gate.json`.** Editing the gate commands after a pass used to report "workspace unchanged — skipped" without running the new commands.
- **Stop hook fails closed on timeout.** A gate that exceeded the hook's fixed 1800 s let the agent finish silently; the budget is now sized from `gate.json` and a timeout blocks the stop.
- **Hooks run from the project root** (`CLAUDE_PROJECT_DIR`). Started from a subfolder, the Stop hook found no gate and let the agent stop.
- **Formatter no longer syncs the project on every edit** (`uv run --no-sync`), and falls back to `ruff` on PATH when the project doesn't pin it.
- Installer leaves a `settings.json` with an unexpected shape untouched instead of crashing.
- CI lints the README as English (it was linted with the Portuguese rules and passed vacuously).
- 3 regression tests, each verified to fail without its fix.

## 0.4.1 — 2026-11-07
- Native Google Antigravity plugin support in `install.py global` (`~/.gemini/config/plugins/ai-quality-pack/` with `plugin.json`, `agents/evaluator.md`, `rules/AGENTS.md`, and `assets/logo.svg`).
- Added `rust` language profile (`Cargo.toml` auto-detection, `cargo fmt`, `cargo clippy`, `cargo test` gates).
- Union-merge-safe `features.jsonl` event log alongside `features.json`.
- Fixed `install_egm()` fallback and `EgmTests` PATH isolation when broken/stub CLIs are present in `/usr/bin`.

## 0.4.0 — 2026-11-07
- `skill-eval`: A/B, A/A noise calibration, ablation, holdout split, non-compensatory guards, leakage critic, reward-hacking guard, history (RRSI, GEPA/gskill, Prime Agent).
- Completion gate (`memory.py gate`) with change detection + opt-in Claude Code Stop hook; stuck detection after 3 evaluator failures.
- `plan-before-code` routes large changes to Google's Elephant-Goldfish Model (`--with-egm`).
- New `ui-ux-review` skill.
- Security: upstream skills pinned to a reviewed SHA; memory digest sanitised and delimited; Windows-safe quoting; task-id collision warnings.

## 0.3.0
- Evaluator skill + subagent; tasks with IDs, notes, links, worktrees; ACE-style playbook; OWASP 2025 mapping; language profiles; cross-platform installer; tests + CI.

## 0.2.0
- Long-horizon memory, lessons, skill-evolve proposals, upstream grill-me.

## 0.1.0
- Base skills, AGENTS.md template, ruff/pyright/pytest gates, STE linter.
