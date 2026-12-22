"""Reproduction and counterexample: a command that shows a difference between the base and the change."""
import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

from .base import (
    COUNTER, DASH_COMMENT, HASH_COMMENT, REPRO, ROOT, SLASH_COMMENT, TEST_PATH_RE, die, ensure, git, run_shell)
from .runlog import clean, event_output, log_event, replay_cmd
from .records import load_features
from .workspace import changed_repo_files, check_env, code_state_hash, load_config, workspace_hash
from .review import tests_confirmed


# ---------------------------------------------------------------- reproduction check
_WHY: Dict[str, str] = {}  # the reason that a command gave for its result, for the `--json` output


def patch_digest(path: str) -> str:
    """Hash of a test file or a test patch. Line ends do not count: the same file on Windows and on Linux is one file."""
    import hashlib
    try:
        return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        return ""


def recorded_test_patches() -> set:
    """The tests that `feature add --test-file` or `--test-patch` recorded. A feature is never rewritten, so these
    tests are from the time of the criteria: their author did not see the change. A test file that was changed after
    that has another hash, and does not count."""
    return {h for f in load_features() for h in (f.get("recorded_tests") or [])}


def repro_before_change() -> bool:
    """True when the verified reproduction used only test patches that were recorded with a feature."""
    try:
        rec = json.loads(REPRO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return rec.get("hash") == workspace_hash() and bool(rec.get("recorded_test"))


def repro_confirmed() -> bool:
    """True when each test of the verified reproduction is one that a person confirmed (`feature confirm`)."""
    try:
        rec = json.loads(REPRO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    ok = {h for f in load_features() if tests_confirmed(f) for h in f["tests_confirmed"]["tests"]}
    used = rec.get("tests") or []
    return rec.get("hash") == workspace_hash() and bool(used) and all(h in ok for h in used)


def repro_fresh() -> bool:
    """True when a reproduction was verified for exactly this workspace."""
    try:
        return json.loads(REPRO.read_text(encoding="utf-8")).get("hash") == workspace_hash()
    except (OSError, ValueError):
        return False


# Options of `repro` and `counterexample` for the run on the base: test patches to apply there, and variables that
# only that run gets (a build directory of its own, for a project with a shared build cache).
_BASE_OPTS: Dict[str, object] = {"patches": [], "env": {}}


def set_base_options(a: argparse.Namespace) -> None:
    patches = []
    for f in getattr(a, "test_patch", None) or []:
        if not Path(f).is_file():
            die(f"--test-patch {f} is not a file")
        patches.append(str(Path(f).resolve()))
    env = {}
    for item in getattr(a, "base_env", None) or []:
        key, sep, value = item.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            die(f"--base-env needs NAME=VALUE (got {clean(item, 60)})")
        env[key] = value
    _BASE_OPTS.update(patches=patches, env=env)


def run_check(test: str, cwd: Path, timeout: int, env: Optional[Dict[str, str]] = None) -> tuple:
    """(exit code or None for a timeout, output) of one check command."""
    try:
        r = run_shell(test, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=check_env(env))
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        return None, f"timeout after {timeout}s"


def run_check_on_base(test: str, test_files: List[str], sha: str, rel: Path, timeout: int, label: str,
                      poison: Optional[List[str]] = None, marker: str = "", poisoned: Optional[List[str]] = None) -> tuple:
    import tempfile
    """Run a check on the base commit: a throw-away git worktree of `sha`, with the test files of the workspace on top.
    A `--test-patch` is applied there: it is for a test that is in a file that the fix changes also (the usual
    place of a unit test in Rust or Go), where a copy of the file brings the fix with it.
    `poison`: paths from the top of the repository whose content becomes `marker` (see `base_seen`)."""
    import shutil
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="repro-"))
    wt = tmp / "base"
    try:
        r = subprocess.run(["git", "worktree", "add", "--detach", str(wt), sha], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            die(f"could not check out {label}: {clean(r.stderr.strip(), 200)}")
        for f in test_files:
            if not Path(f).is_file():
                die(f"--test-file {f} is not a file")
            dst = wt / rel / f
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
        for patch in _BASE_OPTS["patches"]:
            ap = subprocess.run(["git", "apply", "--whitespace=nowarn", patch], cwd=wt, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
            if ap.returncode != 0:
                die(f"--test-patch {Path(patch).name} does not apply on {label}: {clean(ap.stderr.strip(), 200)}. "
                    "The patch must have the test only, with paths from the top of the repository (`git diff` gives them)")
        for name in poison or []:
            target = wt / name
            if target.is_file():
                target.write_text(marker + "\n", encoding="utf-8")
                if poisoned is not None:
                    poisoned.append(name)
        return run_check(test, wt / rel, timeout, _BASE_OPTS["env"] or None)
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)
        subprocess.run(["git", "worktree", "prune"], capture_output=True)


def base_seen(test: str, test_files: List[str], sha: str, rel: Path, timeout: int, label: str) -> Optional[bool]:
    """Does the check load the code of the worktree where it runs? A check that imports the code from an absolute
    path or from an installed package runs the current code in the two runs, and then says nothing about the base.

    The probe runs the check one more time on the base, with each source file that the change touched replaced by
    one unknown name. A check that loads those files fails with that name in its output. None: no answer (the change
    touches no source file that the base has, or the run did not finish)."""
    names = git("diff", "--name-only", "--no-renames", sha, "--", ".", f":(exclude){ROOT.as_posix()}").splitlines()
    tests = {(rel / f).as_posix().lstrip("./") for f in test_files}
    code = [n for n in names if n.rsplit(".", 1)[-1].lower() in (HASH_COMMENT | SLASH_COMMENT | DASH_COMMENT) - {"yml", "yaml", "toml", "cfg", "ini", "mk"}
            and n not in tests and not TEST_PATH_RE.search(n)]
    if not code:
        return None
    marker = "AQP_BASE_PROBE_" + os.urandom(6).hex()
    done: List[str] = []
    rc, out = run_check_on_base(test, test_files, sha, rel, timeout, label, poison=code, marker=marker, poisoned=done)
    if not done or rc is None:
        return None
    return marker in out


def counterexample_fresh() -> Optional[dict]:
    """The counterexample that was shown for exactly this workspace, or None."""
    try:
        rec = json.loads(COUNTER.read_text(encoding="utf-8"))
        return rec if rec.get("hash") == workspace_hash() else None
    except (OSError, ValueError):
        return None


ENV_SHELL_NOT_FOUND_RE = re.compile(
    r"command not found|is not recognized as an internal or external command"
    r"|No such file or directory.*?(?:pytest|python|node|npm|cargo|go)\b",
    re.I,
)
ENV_PY_RUNNER_RE = re.compile(r"No module named ['\"]?(?:pytest|unittest|nose|pip|uv|poetry)\b")
ENV_SYNTAX_RE = re.compile(r"(?:^|\n)(?:SyntaxError|IndentationError|TabError):")
ENV_MOD_NOT_FOUND_RE = re.compile(r"ModuleNotFoundError:\s*No module named ['\"]([^'\"]+)['\"]")
ENV_NODE_MOD_RE = re.compile(r"Cannot find module ['\"]([^'\"./][^'\"]*)['\"]")
PYTEST_ENV_CODES = {
    3: "pytest hit an internal error (exit code 3)",
    4: "pytest command-line usage error (exit code 4)",
    5: "pytest collected no tests (exit code 5)",
}


def _module_in_changed(mod: str, changed_files: Optional[List[str]]) -> bool:
    """True when `mod` matches a module or package path touched by the change (a new module is not a missing dep)."""
    if not changed_files:
        return False
    parts = {mod.split(".")[0], mod.split(".")[-1]}
    for path in changed_files:
        segs = [s[:-3] if s.endswith(".py") else s for s in path.replace("\\", "/").split("/")]
        if parts & set(segs):
            return True
    return False


def check_env_error(test: str, rc: int, out: str, changed_files: Optional[List[str]] = None) -> str:
    """Return a reason when a failing check looks like a missing runner, dependency, syntax or CLI usage error."""
    if rc in (126, 127) or ENV_SHELL_NOT_FOUND_RE.search(out):
        return "the test command could not run (command not found or not executable)"
    if re.search(r"\bpytest\b", test) and rc in PYTEST_ENV_CODES:
        return PYTEST_ENV_CODES[rc]
    if ENV_PY_RUNNER_RE.search(out):
        return "missing Python test runner in the run environment"
    if ENV_SYNTAX_RE.search(out):
        return "syntax error when loading the test"
    m = ENV_MOD_NOT_FOUND_RE.search(out)
    if m and not _module_in_changed(m.group(1), changed_files):
        return f"missing Python dependency `{m.group(1)}` (not added by this change)"
    m = ENV_NODE_MOD_RE.search(out)
    if m and not _module_in_changed(m.group(1), changed_files):
        return f"missing Node package `{m.group(1)}` (node_modules is not tracked)"
    return ""


def _counterexample_on_base(a: argparse.Namespace, sha: str, rel: Path) -> tuple:
    before, before_out = run_check_on_base(a.test, a.test_file, sha, rel, a.timeout, a.base)
    if before == 0:
        return "regression", ("the command passes on the base and fails on the current code: the change changed this "
                              "behaviour. It is a defect only if the request does not want this change; a person decides"), before, before_out
    if before is None:
        return "base-unknown", f"the command fails on the current code; it did not finish on the base ({a.timeout}s)", before, before_out
    seen = base_seen(a.test, a.test_file, sha, rel, a.timeout, a.base)
    if seen is False:
        return "base-not-seen", ("the command fails on the current code. The run on the base did not load the source files "
                                 "that the change touched: the check imports the code from another place (an absolute path, "
                                 "an installed package), so it says nothing about the base. Import the code relative to the "
                                 "current directory, and run the command again"), before, before_out
    if seen:
        return "not-fixed", ("the command fails on the current code and on the base, and the check loads the code of the base: "
                             "the change does not fix it. Check that the two failures are the requirement, not a wrong test"), before, before_out
    return "not-fixed", ("the command fails on the current code and on the base: the change does not fix it. "
                         "Check that the two failures are the requirement, not a missing dependency or a wrong test. "
                         "If the check imports the code from an absolute path or from an installed package, "
                         "the run on the base used the current code: this result then says nothing about the base"), before, before_out


def cmd_counterexample(a: argparse.Namespace) -> None:
    """A defect is shown by a command that fails on the current code. The base says which type of defect it is.

    The command runs on the current code first: when it passes there, it shows no defect. Then it runs on the base
    (as `repro` does). Passes on the base: the change changed this behaviour. Fails on the base too: the change does not fix it,
    or the check fails for a reason that is not the change (a missing dependency, a wrong test): read the output.
    A FAIL of an evaluator without such a command is an opinion.
    """
    ensure()
    if a.check:
        rec = counterexample_fresh()
        print(f"counterexample: shown for this workspace ({rec['kind']})" if rec else "counterexample: none shown for this workspace")
        sys.exit(0 if rec else 1)
    if not a.test:
        die("counterexample needs --test \"<command>\" (and --test-file for each test file that the base does not have)")
    sha = git("rev-parse", "--verify", f"{a.base}^{{commit}}")
    top = git("rev-parse", "--show-toplevel")
    if not sha or not top:
        die(f"counterexample needs a git repository and a known --base (got {a.base})")
    rel = Path.cwd().resolve().relative_to(Path(top).resolve())
    set_base_options(a)
    after, after_out = run_check(a.test, Path("."), a.timeout)
    before = before_out = None
    env_err = "" if (a.expect or after in (0, None)) else check_env_error(a.test, after, after_out)
    if after == 0:
        result, kind, why = "not-shown", "", "the command passes on the current code: it shows no defect"
    elif after is None:
        result, kind, why = "timeout", "", f"the command did not finish on the current code ({a.timeout}s)"
    elif a.expect and a.expect not in after_out:
        result, kind, why = "wrong-failure", "", f"the command fails on the current code, but its output does not contain {a.expect!r}"
    elif env_err:
        result, kind, why = "env-error", "", (f"the command failed due to an environment or usage error: {env_err}. "
                                              "Fix --test, or pass --expect \"<text>\" if this failure is genuinely the defect")
    else:
        result = "shown"
        kind, why, before, before_out = _counterexample_on_base(a, sha, rel)
    with contextlib.suppress(OSError):
        if result == "shown":
            COUNTER.write_text(json.dumps({"hash": workspace_hash(), "test": replay_cmd(a.test), "base": sha, "kind": kind,
                                           "feature": a.id or ""}) + "\n", encoding="utf-8")
        else:
            COUNTER.unlink()
    log_event("counterexample", result=result, kind=kind or None, id=a.id, test=replay_cmd(a.test), base=sha[:12],
              hash=code_state_hash()[:12],
              # Only a run that failed makes a claim to check later; one that passed shows no defect to judge.
              output=event_output(after_out) if after != 0 else "")
    _WHY["text"] = why
    print(f"counterexample {result.upper()}" + (f" ({kind})" if kind else "") + f": {why}")
    if result == "shown":
        print("failure on the current code:\n" + clean(after_out.strip()[-600:], 600))
        if kind == "not-fixed":
            print("failure on the base:\n" + clean((before_out or "").strip()[-400:], 400))
    sys.exit(0 if result == "shown" else 1)


SHARED_BUILD_VARS = ("CARGO_TARGET_DIR", "CARGO_BUILD_TARGET_DIR")
# Options of build tools that take the directory of the compiled files: cmake -B / --build, ctest --test-dir,
# meson -C, cargo --target-dir, swift --build-path, bazel --output_base, dotnet --artifacts-path
BUILD_DIR_OPTION = re.compile(r"(?:^|\s)(-B|-C|--build|--test-dir|--build-dir|--build-path|--target-dir|--output_base|--artifacts-path)"
                              r"(?:=|\s+)(\"[^\"]+\"|'[^']+'|\S+)")


def outside_repo(value: str, top: str) -> bool:
    """True for an absolute directory that is not in the repository. A relative directory, or one in the repository,
    is not in the worktree of the base: each run then has its own."""
    try:
        p = Path(value.strip("\"'"))
        return p.is_absolute() and not (bool(top) and p.resolve().is_relative_to(Path(top).resolve()))
    except (OSError, ValueError):
        return False


def shared_build_dir(cmd: str = "") -> str:
    """What makes the run on the base and the run on the current code use the same compiled files, or "": the
    second run can then use what the first compiled. Seen with cargo on a real project: the outputs of the two runs
    were not the same text (ports, times), so a comparison of the outputs did not find it. Three places are read:
    a variable (cargo, and the names in `"shared_build_env"` of config.json), `.cargo/config.toml`, and an option of
    the command with an absolute directory. Only the cargo variable was seen with the real tool."""
    top = git("rev-parse", "--show-toplevel")
    extra = [str(n) for n in (load_config().get("shared_build_env") or []) if isinstance(n, str)]
    for name in list(SHARED_BUILD_VARS) + extra:
        if os.environ.get(name) and outside_repo(os.environ[name], top):
            return name
    with contextlib.suppress(OSError):  # cargo reads the directory from this file also
        for cfg in (".cargo/config.toml", ".cargo/config"):
            m = re.search(r'(?m)^\s*target-dir\s*=\s*["\']([^"\']+)["\']', Path(cfg).read_text(encoding="utf-8")) if Path(cfg).is_file() else None
            if m and outside_repo(m.group(1), top):
                return f"target-dir in {cfg}"
    for m in BUILD_DIR_OPTION.finditer(cmd or ""):
        if outside_repo(m.group(2), top):
            return f"the option {m.group(1)} of the command"
    return ""


def same_failure(before_out: str, after_out: str) -> bool:
    """The last lines of the two outputs are the same when numbers (times, ports, ids) are left out."""
    tail = lambda out: [re.sub(r"\d+", "N", l.strip()) for l in out.strip().splitlines() if l.strip()][-4:]
    return bool(tail(before_out)) and tail(before_out) == tail(after_out)


def repro_result(a: argparse.Namespace, sha: str, rel: Path, before, before_out: str, after, after_out: str) -> tuple:
    """(result, why) from the two runs of the test: on the base and on the current code. Only `verified` shows a fix."""
    if before == 0:
        result, why = "not-reproduced", "the test passes on the base: it does not show the problem"
        if after == 0 and base_seen(a.test, a.test_file, sha, rel, a.timeout, a.base) is False:
            why += (". The run on the base did not load the source files that the change touched: the test imports the code from "
                    "another place (an absolute path, an installed package). Import the code relative to the current directory")
    elif before is None:
        result, why = "base-timeout", f"the test did not finish on the base ({a.timeout}s)"
    elif a.expect and a.expect not in before_out:
        result, why = "wrong-failure", f"the test fails on the base, but its output does not contain {a.expect!r}"
    elif after != 0:
        result, why = "still-failing", "the test still fails on the current code"
        shared = "" if _BASE_OPTS["env"] else shared_build_dir(a.test)
        if shared:
            fix = (f"--base-env {shared}=<another directory>" if re.fullmatch(r"\w+", shared)
                   else "use a directory in the repository, or a command that compiles again")
            why += (f". This result is not reliable: {shared} is set to a directory outside the repository, so the two runs "
                    "used the same compiled files, and the run on the current code can have used what the base compiled. "
                    f"Run again and give the base its own directory: {fix}")
        elif after is not None and not _BASE_OPTS["env"] and same_failure(before_out, after_out):
            why += (". The last lines of the two outputs are the same. If the project keeps compiled files outside the "
                    "repository (for example CARGO_TARGET_DIR, or a build directory that the two checkouts use), the run on the "
                    "current code can have used the files that the base compiled. Give the base its own directory, "
                    "for example --base-env CARGO_TARGET_DIR=<directory>, or make the command compile again")
    else:
        env_err = "" if a.expect else check_env_error(a.test, before, before_out, changed_repo_files(sha))
        if env_err:
            result = "base-env-error"
            why = (f"the failure on the base looks like an environment or collection error: {env_err}. "
                   "Fix --test / --base-env so the base runs the test, or pass --expect \"<text>\" if this failure is genuinely the defect")
        else:
            result, why = "verified", "the test fails on the base and passes on the current code"
    return result, why


def failure_excerpt(out: str, expect: Optional[str]) -> str:
    """The part of an output to show a person: the lines around the expected text when it is there, else the end.
    The end of the output of a build tool can be build lines only, with the message of the failure far above."""
    out = out.strip()
    at = out.find(expect) if expect else -1
    if at < 0:
        return clean(out[-600:], 600)
    return clean(out[max(0, at - 300):at + 300], 600)


def cmd_repro(a: argparse.Namespace) -> None:
    """A fix is shown by a test that fails on the base commit and passes on the current code.

    The base runs in a throw-away git worktree of `--base`, with the `--test-file` files copied from the
    current workspace on top of it. Limit: files that git does not track (a virtual environment,
    node_modules) are not in that worktree, so the test can fail there for another reason. `--expect`
    names text that the failure on the base must print.
    """
    ensure()
    if a.check:
        ok = repro_fresh()
        print("repro: verified for this workspace" if ok else "repro: no verified reproduction for this workspace")
        sys.exit(0 if ok else 1)
    if not a.test:
        die("repro needs --test \"<command>\" (and --test-file for each test file that the base does not have)")
    sha = git("rev-parse", "--verify", f"{a.base}^{{commit}}")
    top = git("rev-parse", "--show-toplevel")
    if not sha or not top:
        die(f"repro needs a git repository and a known --base (got {a.base})")
    rel = Path.cwd().resolve().relative_to(Path(top).resolve())
    set_base_options(a)

    before, before_out = run_check_on_base(a.test, a.test_file, sha, rel, a.timeout, a.base)
    after, after_out = run_check(a.test, Path("."), a.timeout)

    result, why = repro_result(a, sha, rel, before, before_out, after, after_out)
    # Was the test written before the change? Yes only if each test file and test patch is one that `feature add` recorded.
    used = [patch_digest(f) for f in list(getattr(a, "test_patch", None) or []) + list(getattr(a, "test_file", None) or [])]
    recorded_test = bool(used) and all(h and h in recorded_test_patches() for h in used)
    if result == "verified" and not recorded_test:
        why += (". The test was not recorded before the change (`feature add --test-file`): a test that is written for a "
                "change can agree with a wrong change")
    with contextlib.suppress(OSError):
        if result == "verified":
            REPRO.write_text(json.dumps({"hash": workspace_hash(), "test": replay_cmd(a.test), "base": sha,
                                         "recorded_test": recorded_test, "tests": used}) + "\n", encoding="utf-8")
        else:
            REPRO.unlink()
    # Which output is the evidence is not the same question here as for a counterexample. A counterexample
    # claims the current code is wrong, so the failure to keep is the one on the current code. A repro claims
    # the change fixed something, and the current code passes: what carries the claim is the failure on the
    # base. The docstring above names the way that goes wrong - a file git does not track is absent from the
    # throw-away worktree, so the test can fail on the base for a reason that is not the defect - and the
    # printed line asks the person to check exactly that. Without the text, nobody can check it afterwards.
    log_event("repro", result=result, test=replay_cmd(a.test), base=sha[:12], recorded_test=recorded_test if result == "verified" else None,
              base_output=event_output(failure_excerpt(before_out, a.expect)) if before not in (0, None) else "",
              output=event_output(after_out) if result == "still-failing" else "")
    _WHY["text"] = why
    print(f"repro {result.upper()}: {why}")
    if before not in (0, None):
        print("failure on the base (check that it is the problem and not a missing dependency):\n"
              + failure_excerpt(before_out, a.expect))
    if result == "still-failing":
        print("output on the current code:\n" + clean(after_out.strip()[-600:], 600))
    sys.exit(0 if result == "verified" else 1)
