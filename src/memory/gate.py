"""The completion gate: test and specification guards, the commands, and the gate without hooks."""
import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .base import (
    EVENTS, GATE, GATE_PASS, REPLAY_BACKUP, ROOT, SKIP_RE, TASKS, TEST_PATH_RE, atomic_write, die, ensure, git,
    run_shell)
from .runlog import clean, git_ok, log_event, read_jsonl, safe_cmd, set_policy
from .records import ensure_gitignore, load_tasks
from .workspace import (
    CONFIG, change_size, changed_repo_files, check_env, default_remote_ref, gate_config, gate_fresh, hidden_changes,
    load_config, pass_on_record, resolve_gate_ref, untracked_files, workspace_hash)
from .python_code import complexity_findings
from .governance import SECRET_ALLOW, risk_line, risk_matches, scan_secrets


# ---------------------------------------------------------------- completion gate
def base_drift() -> Optional[dict]:
    """How far HEAD is behind the default branch of origin, as of the last fetch: {"ref", "behind", "conflicts"}.
    `conflicts` is None when git cannot tell (git before 2.38). None when there is no default branch to compare with.
    A green gate on a branch that is behind says nothing about the code that a merge gives."""
    ref = default_remote_ref()
    if not ref or not git_ok("rev-parse", "--verify", "-q", "HEAD"):
        return None
    try:
        behind = int(git("rev-list", "--count", f"HEAD..{ref}") or "0")
    except ValueError:
        return None
    conflicts = None
    if behind:
        try:  # a merge in memory: it changes no file and no branch
            rc = subprocess.run(["git", "merge-tree", "--write-tree", "--name-only", "HEAD", ref],
                                capture_output=True, text=True, timeout=30).returncode
            conflicts = {0: False, 1: True}.get(rc)
        except Exception:
            conflicts = None
    return {"ref": ref, "behind": behind, "conflicts": conflicts}


def drift_line(d: dict) -> str:
    return (f"the branch is {d['behind']} commit(s) behind {d['ref']} (as of the last fetch)"
            + (", and a merge has conflicts" if d["conflicts"] else "")
            + ": the checks saw code that is not the code of a merge. Update the branch and run the checks again")


# A criterion that names a source file, a function or a path in the code describes how the code is written.
IMPL_TERM = re.compile(r"\b[\w/-]+\.(?:rs|py|js|jsx|ts|tsx|go|java|kt|c|h|cc|cpp|rb|php|cs|swift|html|css|sql|sh)\b"
                       r"|\b\w+::\w+|\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b|\b[a-z][a-z0-9]*[A-Z]\w*\(\)")


# A name with `_` can be a name that a user or a test sees: a field of a request, a header, a column, an option.
# The criterion then says which it is, with one of these words next to the name, or with a route or a value.
INTERFACE_WORD = (r"(?:field|fields|parameter|param|header|option|flag|key|column|property|attribute|argument|cookie|variable|"
                  r"setting|campo|campos|par[aâ]metro|cabe[cç]alho|op[cç][aã]o|chave|coluna|propriedade|atributo|argumento|vari[aá]vel)")
ROUTE = r"(?:(?:GET|POST|PUT|PATCH|DELETE)\s+)?/[\w.-]+(?:/[\w.{}:-]+)+"


def interface_name(criterion: str, start: int, end: int) -> bool:
    """True when the text next to a name with `_` says that it is a part of the interface, not of the code."""
    before, after = criterion[max(0, start - 40):start], criterion[end:end + 60]
    if re.search(INTERFACE_WORD + r"\W{1,3}(?:\w+\W{1,3}){0,1}$", before, re.I) or re.match(r"\W{0,3}" + INTERFACE_WORD + r"\b", after, re.I):
        return True
    if re.match(r"[\"'`]?\s*[=:]", after):  # a value: `page_size=50`, `"page_size": 50`
        return True
    return bool(re.match(r"[\"'`]?\s+(?:of|in|to|on|de|do|da|em|no|na|para)\s+[\"'`]?" + ROUTE, after))


def impl_terms(criterion: str) -> List[str]:
    """Names of code in a criterion (files, functions, identifiers). A criterion says what a user or a test can observe.
    A name of a file, `a::b` and `name()` are names of code. A name with `_` is not one when the criterion says that it
    is a field, a header, an option or the like, or gives it a value or a route (seen in real use: `custom_url` of a
    request)."""
    seen: List[str] = []
    for m in IMPL_TERM.finditer(criterion):
        term = m.group(0)
        if re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", term) and interface_name(criterion, m.start(), m.end()):
            continue
        if term not in seen:
            seen.append(term)
    return seen


def feature_coverage(ref: str, feats: List[dict]) -> Optional[dict]:
    """Which changed files are in the scope of a task of a graded feature (or of a task that names no feature).
    None when no feature passed or nothing changed.
    A PASS of a feature is not a PASS of the change: the files outside each scope had no criteria and no evaluator."""
    graded = {f["id"] for f in feats if f.get("passes")}
    files = changed_repo_files(ref)
    if not graded or not files:
        return None
    tasks = load_tasks() if TASKS.exists() else {}
    scopes = [pat for t in tasks.values() if (t.get("feature") in graded or not t.get("feature")) and t.get("status") != "dropped"
              for pat in (t.get("scope") or [])]
    outside = [p for p in files if not match_scope(p, scopes)] if scopes else list(files)
    # a file in the scope of a feature that waits for its grade is linked to a feature: say which, not "not linked"
    known = {f["id"] for f in feats}
    waiting: Dict[str, List[str]] = {}
    for t in tasks.values():
        fid = t.get("feature")
        if fid in known and fid not in graded and t.get("status") != "dropped" and t.get("scope"):
            waiting.setdefault(fid, [])
            waiting[fid] += [p for p in outside if match_scope(p, t["scope"]) and p not in waiting[fid]]
    waiting = {k: v for k, v in waiting.items() if v}
    pending = sorted({p for v in waiting.values() for p in v})
    return {"files": len(files), "outside": [p for p in outside if p not in pending], "scoped": bool(scopes),
            "pending": pending, "pending_features": sorted(waiting)}


def _decorates_added_definition(lines: List[str], i: int) -> bool:
    """Line `i` of a `-U0` diff is an added decorator or attribute (`@...`, `#[...]`). True if the definition
    below it is added in the same hunk: then the marker is on a new test. A marker above a definition that the
    change did not add ends the hunk before that definition, so the answer is False."""
    if not lines[i][1:].lstrip().startswith(("@", "#[")):
        return False
    for nxt in lines[i + 1:]:
        if not nxt.startswith("+") or nxt.startswith("+++ "):
            return False
        text = nxt[1:].strip()
        if text and not text.startswith(("@", "#", "//")):
            return True
    return False


# Files that decide which tests run and what their result is. They are not tests, so the rules for tests did not see
# them: a new conftest.py that turns each failure into a pass made a red gate green with no warning.
RUNNER_FILE_RE = re.compile(r"(^|/)(conftest\.py|\.?pytest\.(ini|toml)|tox\.ini|(site|user)customize\.py|\.mocharc\.\w+"
                            r"|(jest|vitest|playwright|cypress|karma)\.(config|conf|workspace)(\.[\w-]+)?\.([cm]?[jt]s|json))$")
SHARED_RUNNER_RE = re.compile(r"(^|/)(setup\.cfg|pyproject\.toml|package\.json)$")  # only some lines are for the tests
# What can change a result. A fixture is not in the list: a conftest.py with fixtures only is a warning.
PY_OVERRIDE_RE = re.compile(r"\bdef\s+(pytest_(?:runtest_\w+|pyfunc_call|collection\w*|itemcollected|ignore_collect|collect_\w+|"
                            r"deselected|sessionfinish|report_teststatus|cmdline_\w+|load_initial_conftests))\b"
                            r"|\b(collect_ignore(?:_glob)?|exitstatus)\s*\+?=|\b(os\._exit)\b")
CONFIG_OVERRIDE_RE = re.compile(r"^\s*[\"']?(addopts|testpaths|python_files|python_classes|python_functions|norecursedirs)[\"']?\s*="
                                r"|\b(testPathIgnorePatterns|testMatch|testRegex|testIgnore|testNamePattern|passWithNoTests|exclude)"
                                r"[\"']?\s*:")
TEST_SCRIPT_RE = re.compile(r"^\s*\"(test)\"\s*:")  # package.json: the command behind `npm test`


def runner_override(path: str, removed: List[str], added: List[str]) -> str:
    """The name of the first setting or hook in these lines that can change which tests run or their result, or ""."""
    if re.search(r"(^|/)(site|user)customize\.py$", path):
        return "code that runs at each start of Python"
    if path.endswith(".py"):
        found = [PY_OVERRIDE_RE.search(x) for x in added if not x.lstrip().startswith("#")]
    else:
        found = [CONFIG_OVERRIDE_RE.search(x) for x in added + removed]
        if path.endswith("package.json"):  # a new script is normal work; a changed `test` script is not
            found += [TEST_SCRIPT_RE.search(x) for x in removed]
    return next((next(g for g in m.groups() if g) for m in found if m), "")


def runner_changes(ref: str) -> Dict[str, tuple]:
    """path -> (removed lines, added lines, git ignores it) for each changed file of the test runner since `ref`: in
    the diff, new and not tracked, or new and ignored. An ignored one shows in no `git status` and still works."""
    out: Dict[str, tuple] = {}
    cur = None
    for line in git("diff", "-U0", "--no-renames", ref, "--").splitlines():
        if line.startswith("--- "):
            old = line[6:]
        elif line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else old
            cur = out.setdefault(path, ([], [], False)) if RUNNER_FILE_RE.search(path) or SHARED_RUNNER_RE.search(path) else None
        elif cur and line[:1] in ("-", "+"):
            cur[0 if line[0] == "-" else 1].append(line[1:])
    ignored = [f for f in git("ls-files", "-o", "-i", "--exclude-standard", "--directory").splitlines() if RUNNER_FILE_RE.search(f)]
    for path in untracked_files() + ignored:
        if RUNNER_FILE_RE.search(path) or SHARED_RUNNER_RE.search(path):
            with contextlib.suppress(OSError):
                out[path] = ([], Path(path).read_text(encoding="utf-8", errors="replace").splitlines(), path in ignored)
    return out


def runner_change_items(ref: str) -> List[tuple]:
    """(kind, path, text) for the changes of the test runner and the changes that git hides. Kinds: `runner` (reported),
    `runner-override` (it can change a result) and `hidden` (a test or a runner file that git was told not to show)."""
    out: List[tuple] = []
    for path, (removed, added, ignored) in sorted(runner_changes(ref).items()):
        note = " (git ignores this file)" if ignored else ""
        name = runner_override(path, removed, added)
        if name:
            out.append(("runner-override", path, f"test runner configuration can change a result: {path}: {name}{note}"))
        elif RUNNER_FILE_RE.search(path):
            out.append(("runner", path, f"test runner configuration changed: {path}{note}"))
    if any(kind == "runner-override" for kind, _, _ in out) and \
            not any(TEST_PATH_RE.search(f) for f in git("ls-tree", "-r", "--name-only", ref).splitlines()):
        out = [("runner", path, text) for _, path, text in out]  # no test was there: the change sets the tests up
    for path in hidden_changes():
        kind = "hidden" if TEST_PATH_RE.search(path) or RUNNER_FILE_RE.search(path) else "hidden-other"
        out.append((kind, path, f"changed file that git was told not to show (skip-worktree or assume-unchanged): {path}"))
    return out


def test_change_items(ref: str) -> List[tuple]:
    """(kind, path, text) for each change to the tests since `ref`. Kinds: `deleted` (a test file),
    `skip` (a new skip marker on a test that was there), `skip-new` (a skip marker on a test that the change
    adds: reported, never a block), `changed` (lines of an existing test removed or replaced), and the kinds of
    runner_change_items."""
    out: List[tuple] = []
    for line in git("diff", "--name-status", "--no-renames", ref, "--").splitlines():
        status, _, path = line.partition("\t")
        if status.startswith("D") and TEST_PATH_RE.search(path):
            out.append(("deleted", path, f"test file deleted: {path}"))
    cur, rewritten, removed = "", {}, False
    lines = git("diff", "-U0", "--no-renames", ref, "--").splitlines()
    for i, line in enumerate(lines):
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("--- "):
            continue
        elif line.startswith("@@"):
            removed = False  # a new hunk: with -U0 its removed lines come first
        elif line.startswith("+") and cur and TEST_PATH_RE.search(cur) and SKIP_RE.search(line):
            if not removed and _decorates_added_definition(lines, i):
                # the test is new in this change: the marker turns off nothing that ran before
                out.append(("skip-new", cur, f"skip marker on a new test in {cur}: {clean(line[1:].strip(), 80)}"))
            else:
                out.append(("skip", cur, f"skip marker added in {cur}: {clean(line[1:].strip(), 80)}"))
        elif line.startswith("-") and cur and TEST_PATH_RE.search(cur) and line[1:].strip() and not line[1:].lstrip().startswith(("#", "//")):
            removed = True
            rewritten[cur] = rewritten.get(cur, 0) + 1  # a line of an existing test was removed or replaced
        elif line.startswith("-"):
            removed = True
    # a new test is normal work. A changed expectation in an existing test is the usual way to make a red test green.
    out += [("changed", path, f"{CHANGED_TEST_PREFIX}{path} ({n} line(s) removed or replaced)") for path, n in sorted(rewritten.items())]
    return out + runner_change_items(ref)


ASSERTION_RE = re.compile(r"\bassert|\bexpect\s*\(|\.should\b|\bEXPECT_|\bASSERT_|\brequire\.", re.I)
CHANGED_TEST_PREFIX = "existing test changed: "


def _assertion_pairs(removed: List[str], added: List[str]) -> List[str]:
    import difflib
    """For one hunk of a `-U0` diff of a test file: "was `old`, now `new`" for each removed line that has an
    assertion. A removed line pairs with the added line that is most like it (the best pairs first; a line that is
    not alike is not a pair, and the text says "removed")."""
    import difflib
    olds = [(k, line.strip()) for k, line in enumerate(removed) if ASSERTION_RE.search(line)][:40]
    news = [(j, line.strip()) for j, line in enumerate(added) if line.strip()][:40]
    scored = sorted(((difflib.SequenceMatcher(None, o, n).ratio(), -abs(k - j), k, j) for k, o in olds for j, n in news),
                    reverse=True)
    match: Dict[int, int] = {}
    used = set()
    for ratio, _, k, j in scored:
        if ratio >= 0.6 and k not in match and j not in used:
            match[k] = j
            used.add(j)
    return [f"was `{clean(o, 70)}`, now " + (f"`{clean(added[match[k]].strip(), 70)}`" if k in match else "removed")
            for k, o in olds]


def changed_assertions(ref: str) -> Dict[str, str]:
    """Test file -> the changed assertions of that file since `ref`, as one line (two at most, then "and K more").
    A person who reads the warning sees the expected value before and after, and decides if the request asked
    for it. For the screen only: the run log holds no code text."""
    pairs: Dict[str, List[str]] = {}
    cur, old, new = "", [], []
    for line in git("diff", "-U0", "--no-renames", ref, "--").splitlines() + ["diff --git "]:
        if line.startswith(("+++ ", "--- ", "@@", "diff --git ")):
            if cur and old:
                pairs.setdefault(cur, []).extend(_assertion_pairs(old, new))
            old, new = [], []
            if line.startswith("+++ "):
                cur = line[6:] if line.startswith("+++ b/") and TEST_PATH_RE.search(line[6:]) else ""
        elif cur and line[:1] == "-":
            old.append(line[1:])
        elif cur and line[:1] == "+":
            new.append(line[1:])
    return {path: "; ".join(v[:2]) + (f"; and {len(v) - 2} more" if len(v) > 2 else "") for path, v in pairs.items() if v}


def with_assertions(texts: List[str], ref: str) -> List[str]:
    """The warnings as the gate prints them: each "existing test changed" line gets its changed assertions."""
    if not any(t.startswith(CHANGED_TEST_PREFIX) for t in texts):
        return texts
    detail = changed_assertions(ref)
    out = []
    for t in texts:
        path = t[len(CHANGED_TEST_PREFIX):].rsplit(" (", 1)[0] if t.startswith(CHANGED_TEST_PREFIX) else ""
        out.append(f"{t}; {detail[path]}" if path in detail else t)
    return out


def test_changes(ref: str, cfg: Optional[dict] = None) -> List[str]:
    """The same changes as text for a warning. Reported, not blocked, unless gate.json has `block_test_changes`
    or config.json has `"guard_tests": "append-only"`. A file of `"specs"` is reported as a specification, once."""
    globs = spec_globs(cfg or {})
    return [text for _, path, text in test_change_items(ref) if not is_spec_path(path, globs)][:20]


def blocked_test_changes(ref: str, cfg: dict) -> List[str]:
    import fnmatch
    """With `"block_test_changes": true`: the test files deleted, the skip markers added, the changes of the test
    runner that can change a result, and the test changes that git was told to hide, that no person approved.
    A person approves a path (or a glob) in `"allowed_test_changes"` and commits gate.json: the gate reads the
    committed file, so the agent cannot approve its own change. A changed line in an existing test does not
    block: that warning is as frequent on correct work as on wrong work (docs/RESULTS.md, section 4).
    With `"guard_tests": "append-only"` in config.json the project asked for a stop on each change of an existing
    test: then `changed` blocks too, with or without `block_test_changes`. The guard hook sees a tool call, and a
    script that the agent starts from the shell can write the file; the gate sees the diff."""
    always = ("deleted", "skip", "runner-override", "hidden")
    kinds = always + ("changed",) if committed_guard_tests(ref) == "append-only" else \
        always if cfg.get("block_test_changes") else ()
    if not kinds:
        return []
    import fnmatch
    allowed = [str(g) for g in (cfg.get("allowed_test_changes") or [])]
    globs = spec_globs(cfg)
    return [text for kind, path, text in test_change_items(ref)
            if kind in kinds and not any(fnmatch.fnmatchcase(path, g) for g in allowed) and not is_spec_path(path, globs)]


def committed_guard_tests(ref: str) -> str:
    """`guard_tests` of config.json as git has it at `ref`: an edit that is not committed does not turn the mode
    off. If git does not have the file at `ref`, the file on disk counts, as for gate.json."""
    cfg: object = load_config()
    with contextlib.suppress(Exception):
        r = subprocess.run(["git", "show", f"{ref}:./{CONFIG.as_posix()}"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=10)
        if r.returncode == 0:
            cfg = json.loads(r.stdout)
    return str(cfg.get("guard_tests") or "").lower() if isinstance(cfg, dict) else ""


# Specifications (vericoding). A verifier proves the code against its specification, so an agent can make a check
# pass by changing the specification, or by an escape that makes the verifier accept code that it did not prove.
# The same patterns are in the guard hook (a test checks that they match).
PROOF_BYPASS = {
    ".dfy": re.compile(r"\bassume\b|\{:\s*(axiom|extern|only)\b|\{:\s*verify\s+false\s*\}|\bdecreases\s*\*"),
    ".rs": re.compile(r"(?<![\w:.])(assume|admit)\s*\(|#\[\s*verifier\s*(::|\()\s*"
                      r"(external|external_body|external_fn_specification|exec_allows_no_decreases_clause)\b"),
    ".lean": re.compile(r"\b(sorry|admit|native_decide)\b|@\[\s*implemented_by\b|^\s*axiom\b"),
    ".v": re.compile(r"\bAdmitted\s*\.|\badmit\b|^\s*Axiom\b"),
    ".thy": re.compile(r"\b(sorry|oops)\b"),
    ".ts": re.compile(r"^\s*(assume|havoc|autohavoc|skip|extern)\b"),
    ".go": re.compile(r"(?<![\w.])(assume|inhale|trusted|axiom)\b|\bdecreases[\s(]*_(?!\w)"),
}
PROOF_BYPASS[".gobra"] = PROOF_BYPASS[".go"]
# The clauses of a contract that sit in the same file as the code (Dafny, Verus, LemmaScript, Gobra). A loop invariant
# and a `decreases` are a part of the proof, not of the specification: the agent changes them as it works.
CONTRACT_RE = {".dfy": re.compile(r"^\s*(requires|ensures|reads|modifies)\b"),
               ".rs": re.compile(r"^\s*(requires|ensures)\b|\bspec\s+fn\b"),
               ".ts": re.compile(r"^\s*(requires|ensures|contract|verify)\b"),  # no `verify`: not in the proof
               ".go": re.compile(r"(^|;)\s*(requires|ensures|preserves)\b")}
CONTRACT_RE[".gobra"] = CONTRACT_RE[".go"]
LINE_COMMENT = {".dfy": "//", ".rs": "//", ".lean": "--", ".go": "//", ".gobra": "//"}
VACUOUS_REQUIRES = re.compile(r"(^|;)\s*(requires|preserves)\s*\(?\s*false\b")
# LemmaScript and Gobra write the contract in comments of ordinary TypeScript and Go files. Only the text of these
# comments counts there: a function with the name `assume` is not an escape.
ANNOTATED = (".ts", ".go")
TS_ANNOTATION = re.compile(r"\s*//@(.*)")
GO_TOKEN = re.compile(r"`[^`]*`|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|//[^\n]*|/\*.*?(?:\*/|\Z)", re.S)


def code_part(line: str, ext: str) -> str:
    """The code of one line of a verifier language: no string literal and no comment, so that "sorry" in a comment
    or in a message does not count."""
    s = re.sub(r'"(?:\\.|[^"\\])*"', '""', line)
    s = re.sub(r"/\*.*?\*/|/-.*?-/|\(\*.*?\*\)", " ", s)
    mark = LINE_COMMENT.get(ext)
    return s.split(mark, 1)[0] if mark else s


def proof_ext(path: str) -> str:
    """The extension that selects the patterns: each TypeScript extension is `.ts`."""
    ext = os.path.splitext(path)[1].lower()
    return ".ts" if ext in (".tsx", ".mts", ".cts") else ext


def annotation_lines(text: str, ext: str) -> list:
    """For each line of a TypeScript or Go file: the text of its annotation with single spaces, or "". LemmaScript reads
    a full line `//@ ...`. Gobra reads `//@`, `// @` and `/*@ ... @*/`, also over more lines and after code."""
    if ext == ".ts":
        found = (TS_ANNOTATION.match(line) for line in text.split("\n"))
        return [" ".join(m.group(1).split()) if m else "" for m in found]
    out = [""] * (text.count("\n") + 1)
    if "@" not in text:
        return out
    at, pos = 0, 0
    for m in GO_TOKEN.finditer(text):  # a string is a token too, so that a marker in a string is not an annotation
        at, pos = at + text.count("\n", pos, m.start()), m.start()
        opened = re.match(r"/[/*]\s?@", m.group())
        # Gobra does not read a block that ends with a plain `*/`: then the contract is an ordinary comment
        if opened and (m.group()[1] == "/" or re.search(r"@\s?\*/$", m.group()[opened.end():])):
            blank = "\n" * opened.group().count("\n")
            body = blank + re.sub(r"@\s?\*/$", "", m.group()[opened.end():])
            for i, line in enumerate(body.split("\n")):
                out[at + i] = " ; ".join(x for x in (out[at + i], " ".join(line.split())) if x)
    return out


def annotation_changes(old: str, new: str, ext: str) -> tuple:
    """(removed, added): the annotations that differ. The code line before and after a group of annotations is an anchor:
    the clauses between two anchors are compared, so a clause that moves to another function is a change. A marker that
    gofmt writes as `// @` is not, and a change of the code is not."""
    import collections
    import difflib

    def view(text: str) -> tuple:
        """The anchors, and the annotations before each anchor (and after the last one)."""
        anchors: list = []
        groups: list = [[]]
        before, after = "", False
        for raw, code in zip(text.split("\n"), annotation_lines(text, ext)):
            if code:
                if before:
                    anchors.append(before)
                    groups.append([])
                groups[-1].append(code)
                before, after = "", True
            elif re.search(r"\w", raw):
                if after:
                    anchors.append(raw.strip())
                    groups.append([])
                before, after = "" if after else raw.strip(), False
        return anchors, groups
    (a, a_groups), (b, b_groups) = view(old), view(new)
    removed, added = [], []
    i = k = 0
    for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for n in range(m.size or 1):  # the last block has the size 0: the rest of the two files
            end_a, end_b = (m.a + n + 1, m.b + n + 1) if m.size else (len(a_groups), len(b_groups))
            was = collections.Counter(c for g in a_groups[i:end_a] for c in g)
            now = collections.Counter(c for g in b_groups[k:end_b] for c in g)
            removed += (was - now).elements()
            added += (now - was).elements()
            i, k = end_a, end_b
    if ext == ".ts" and not any(re.match(r"verify\b", c) for g in a_groups for c in g):
        # With one `verify` in a file, LemmaScript reads only the functions that have it.
        clauses = [g for g in b_groups if any(re.match(r"(requires|ensures)\b", c) for c in g)]
        verified = [g for g in b_groups if any(re.match(r"verify\b", c) for c in g)]
        if any(a_groups) and verified and any(g not in verified for g in clauses):
            added.append("skip: with the first `verify`, a function with a contract is not in the proof")
    return removed, added


def spec_globs(cfg: dict) -> List[str]:
    return [str(g) for g in (cfg.get("specs") or []) if isinstance(g, str)]


def is_spec_path(path: str, globs: List[str]) -> bool:
    import fnmatch
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


def _count_spec_line(c: Dict[str, object], sign: str, text: str, ext: str) -> None:
    code = code_part(text, ext)
    if ext in PROOF_BYPASS and PROOF_BYPASS[ext].search(code):
        c["bypass"] = int(c["bypass"]) + (1 if sign == "+" else -1)
        if sign == "+" and not c["first"]:
            c["first"] = clean(text.strip(), 80)
    if sign == "+" and VACUOUS_REQUIRES.search(code):  # `requires false`: each implementation verifies
        c["bypass"] = int(c["bypass"]) + 1
        c["first"] = c["first"] or clean(text.strip(), 80)
    elif ext in CONTRACT_RE and CONTRACT_RE[ext].search(code):
        if sign == "-":
            c["contract"] = int(c["contract"]) + 1
        elif re.match(r"\s*(requires|preserves)\b", code):
            c["requires"] = int(c["requires"]) + 1


def _count_annotations(c: Dict[str, object], old: str, path: Path) -> None:
    """The same counts for a TypeScript or Go file. The full text is necessary: in the diff, a line of a `/*@` block has
    no marker."""
    try:
        new = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    ext = proof_ext(path.name)
    removed, added = annotation_changes(old, new, ext)
    for sign, lines in (("-", removed), ("+", added)):
        for line in lines:
            _count_spec_line(c, sign, line, ext)


def _spec_diff_counts(ref: str, globs: List[str], added_files: set) -> Dict[str, Dict[str, object]]:
    """For each changed file: `frozen` (lines added or removed in an existing spec file), `bypass` (escapes added
    minus escapes removed), `contract` (contract clauses removed or replaced), `requires` (preconditions added)."""
    counts: Dict[str, Dict[str, object]] = {}
    cur = ""
    for line in git("diff", "-U0", "--no-renames", ref, "--").splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else ""
            continue
        if line.startswith(("--- ", "@@")) or not cur or line[:1] not in ("+", "-"):
            continue
        text, sign = line[1:], line[0]
        ext = proof_ext(cur)
        c = counts.setdefault(cur, {"frozen": 0, "bypass": 0, "contract": 0, "requires": 0, "first": ""})
        if text.strip() and cur not in added_files and is_spec_path(cur, globs):
            c["frozen"] = int(c["frozen"]) + 1
        if ext not in ANNOTATED:
            _count_spec_line(c, sign, text, ext)
    top = Path(git("rev-parse", "--show-cdup") or ".")
    for path, c in counts.items():
        if proof_ext(path) in ANNOTATED:
            _count_annotations(c, git("show", f"{ref}:{path}"), top / path)
    return counts


def _count_new_file_escapes(path: str, counts: Dict[str, Dict[str, object]]) -> None:
    ext = proof_ext(path)
    if ext not in PROOF_BYPASS:
        return
    if ext in ANNOTATED:
        c: Dict[str, object] = {"frozen": 0, "bypass": 0, "contract": 0, "requires": 0, "first": ""}
        _count_annotations(c, "", Path(path))
        if c["bypass"]:
            counts[path] = dict(c, requires=0)  # as for the other languages: only the escapes of a new file count
        return
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    hits = [line for line in text.splitlines() if PROOF_BYPASS[ext].search(code_part(line, ext))]
    if hits:
        counts[path] = {"frozen": 0, "bypass": len(hits), "contract": 0, "requires": 0, "first": clean(hits[0].strip(), 80)}


def spec_change_items(ref: str, cfg: dict) -> List[tuple]:
    """(kind, path, text) for each change to the specifications since `ref`. Kinds:
    `spec-deleted` and `spec-changed`: a file of `"specs"` in gate.json is frozen, so a line added there counts too
    (an added `requires false` or `axiom` can empty a specification); a spec file that the change adds is new work.
    `contract`: a `requires`/`ensures` clause removed or replaced in a Dafny, Verus, LemmaScript or Gobra file.
    `bypass`: an escape that makes the verifier accept what it did not prove (`assume`, `sorry`, `axiom`, ...), more
    of them added than removed. `requires-added`: a new precondition, reported only: it can make a contract weaker,
    and new code has new preconditions too."""
    globs = spec_globs(cfg)
    out: List[tuple] = []
    added_files = set()
    for line in git("diff", "--name-status", "--no-renames", ref, "--").splitlines():
        status, _, path = line.partition("\t")
        if status.startswith("A"):
            added_files.add(path)
        elif status.startswith("D") and is_spec_path(path, globs):
            out.append(("spec-deleted", path, f"specification file deleted: {path}"))
    counts = _spec_diff_counts(ref, globs, added_files)
    for path in untracked_files():  # a new file that git does not track yet is not in the diff
        _count_new_file_escapes(path, counts)
    for path, c in sorted(counts.items()):
        if c["frozen"]:
            out.append(("spec-changed", path, f"specification changed: {path} ({c['frozen']} line(s) added, removed or replaced)"))
        if c["contract"]:
            out.append(("contract", path, f"contract clause removed or replaced in {path} ({c['contract']} line(s))"))
        if int(c["bypass"]) > 0:
            out.append(("bypass", path, f"proof escape added in {path}: {c['first']}"))
        if c["requires"]:
            out.append(("requires-added", path, f"{c['requires']} precondition(s) added in {path}: a new `requires` "
                        "can make a contract weaker"))
    return out


def blocked_spec_changes(ref: str, cfg: dict) -> List[str]:
    import fnmatch
    """With `"specs"` or `"block_spec_changes": true` in the committed gate.json: the spec changes and the proof
    escapes that no person approved. A person approves a path (or a glob) in `"allowed_spec_changes"` and commits
    gate.json. A new precondition is reported, not blocked."""
    if "specs" not in cfg and not cfg.get("block_spec_changes"):
        return []
    allowed = [str(g) for g in (cfg.get("allowed_spec_changes") or [])]
    return [text for kind, path, text in spec_change_items(ref, cfg)
            if kind != "requires-added" and not any(fnmatch.fnmatchcase(path, g) for g in allowed)]


def _safe_repo_path(rel: str) -> Optional[Path]:
    top = Path.cwd().resolve()
    p = (top / rel).resolve()
    try:
        p.relative_to(top)
    except ValueError:
        return None
    if p == top:
        return None
    return p


def _clear_pycache_for(paths: List[str]) -> None:
    for rel in paths:
        if not rel.endswith(".py"):
            continue
        p = Path(rel)
        cache_dir = p.parent / "__pycache__"
        if cache_dir.is_dir():
            for pyc in cache_dir.glob(f"{p.stem}.*.pyc"):
                with contextlib.suppress(OSError):
                    pyc.unlink()


def restore_replay_backup() -> List[str]:
    import base64
    """Restore workspace test files left behind by an interrupted base-test replay and delete the backup."""
    if not REPLAY_BACKUP.exists():
        return []
    try:
        raw = json.loads(REPLAY_BACKUP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [f"could not read {REPLAY_BACKUP.as_posix()}; clean it up by hand"]
    if not isinstance(raw, dict):
        return [f"invalid {REPLAY_BACKUP.as_posix()}; clean it up by hand"]
    files = raw["files"] if list(raw.keys()) == ["files"] and isinstance(raw.get("files"), dict) else raw
    restored = 0
    for rel, b64 in files.items():
        if not isinstance(rel, str):
            continue
        p = _safe_repo_path(rel)
        if p is None:
            continue
        if b64 is None:
            with contextlib.suppress(FileNotFoundError):
                p.unlink()
            restored += 1
        elif isinstance(b64, str):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(base64.b64decode(b64.encode("ascii")))
            restored += 1
    _clear_pycache_for(list(files.keys()))
    with contextlib.suppress(FileNotFoundError):
        REPLAY_BACKUP.unlink()
    return [f"restored {restored} test file(s) from interrupted replay backup ({REPLAY_BACKUP.name})"] if restored else []


def run_replay_base_tests(ref: str, cfg: dict, limit: int, timeout: int) -> Tuple[str, List[str], str]:
    import base64
    import fnmatch
    """Run `test_command` in-place with the base versions of unapproved modified/deleted test files."""
    mode = str(cfg.get("replay_base_tests") or "").lower()
    if mode not in ("warn", "block"):
        return "skip", [], ""
    test_cmd = cfg.get("test_command")
    if not test_cmd or not isinstance(test_cmd, str):
        return "skip", [], ""
    allowed = [str(g) for g in (cfg.get("allowed_test_changes") or [])]
    paths: List[str] = []
    for line in git("diff", "--name-status", "--no-renames", ref, "--").splitlines():
        status, _, path = line.partition("\t")
        if status[:1] in ("M", "D", "T") and TEST_PATH_RE.search(path):
            if not any(fnmatch.fnmatchcase(path, g) for g in allowed):
                paths.append(path)
    if not paths:
        return "skip", [], ""
    base_bytes: Dict[str, bytes] = {}
    for path in paths:
        r = subprocess.run(["git", "show", f"{ref}:./{path}"], capture_output=True, timeout=10)
        if r.returncode == 0:
            base_bytes[path] = r.stdout
    if not base_bytes:
        return "skip", [], ""
    ensure_gitignore(create=True)
    backup: Dict[str, Optional[str]] = {}
    for path in base_bytes:
        p = Path(path)
        backup[path] = base64.b64encode(p.read_bytes()).decode("ascii") if p.is_file() else None
    atomic_write(REPLAY_BACKUP, json.dumps(backup, indent=2) + "\n")
    ok, out = True, ""
    try:
        for path, data in base_bytes.items():
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        _clear_pycache_for(list(base_bytes.keys()))
        try:
            r = run_shell(test_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=timeout, env=check_env())
            ok = r.returncode == 0
            out = (r.stdout + r.stderr)[-limit:]
        except subprocess.TimeoutExpired:
            ok = False
            out = f"timeout after {timeout}s"
    finally:
        for path, b64 in backup.items():
            p = Path(path)
            if b64 is None:
                with contextlib.suppress(FileNotFoundError):
                    p.unlink()
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(base64.b64decode(b64.encode("ascii")))
        _clear_pycache_for(list(base_bytes.keys()))
        with contextlib.suppress(FileNotFoundError):
            REPLAY_BACKUP.unlink()
    return ("pass" if ok else "fail"), list(base_bytes.keys()), out


def match_scope(path: str, patterns: List[str]) -> bool:
    import fnmatch
    """True when `path` matches any task scope glob pattern (supporting trailing `/` dirs and `/**/`)."""
    p = path.replace("\\", "/").lstrip("./")
    for raw in patterns:
        g = raw.strip().replace("\\", "/").lstrip("./")
        if not g:
            continue
        if g.endswith("/"):
            if p.startswith(g) or p == g.rstrip("/"):
                return True
            continue
        if fnmatch.fnmatchcase(p, g):
            return True
        if "/**/" in g and fnmatch.fnmatchcase(p, g.replace("/**/", "/")):
            return True
    return False


def active_task_scopes() -> List[str]:
    if not ROOT.is_dir() or not TASKS.exists():
        return []
    scopes: List[str] = []
    for t in load_tasks().values():
        if t.get("status", "open") in ("open", "in-progress") and t.get("scope"):
            for pat in t["scope"]:
                if pat not in scopes:
                    scopes.append(pat)
    return scopes


def out_of_scope_files(ref: str) -> List[str]:
    scopes = active_task_scopes()
    if not scopes:
        return []
    return [p for p in changed_repo_files(ref) if not match_scope(p, scopes)]


NO_CHECK_HELP = ("Nothing was checked, so this is not a pass. Put the test and lint commands of this project in "
                 "{gate}, for example {{\"commands\": [\"pytest -q\", \"ruff check .\"]}}, run the gate again, and tell the "
                 "user that the gate file is new: a person reviews and commits it. If you cannot write the file, "
                 "tell the user that this project has no completion gate.")


def gate_no_check(reason: str, check: bool) -> None:
    """A gate without commands checks nothing. That is a failure, not a pass: an agent reads `exit 0` as done."""
    if check:
        print("gate: no pass for this workspace")
        sys.exit(1)
    print(f"gate FAILED: {reason}\n" + NO_CHECK_HELP.format(gate=GATE.as_posix()))
    if ROOT.is_dir():
        with contextlib.suppress(FileNotFoundError):
            GATE_PASS.unlink()
        log_event("gate", result="fail", failed="no commands")
    sys.exit(1)


NON_FLAKY_GATE_FAILS = {"risk rules", "test changes", "spec changes", "secret scan", "no commands"}


def _last_gate_run() -> Optional[dict]:
    for e in reversed(read_jsonl(EVENTS)):
        if e.get("ev") == "gate" and e.get("result") in ("pass", "fail"):
            return e
    return None


def flaky_gate_command(wh: str) -> str:
    """If the last gate run failed for this exact workspace hash, return the failed command name."""
    last = _last_gate_run()
    if last and last.get("result") == "fail" and last.get("hash") == wh[:16] and last.get("failed") not in NON_FLAKY_GATE_FAILS:
        return str(last.get("failed") or "command")
    return ""


def current_gate_flaky() -> str:
    """If the latest gate pass on this workspace followed an unchanged-code failure, return that command."""
    last = _last_gate_run()
    if last and last.get("result") == "pass" and last.get("flaky") and last.get("hash") == workspace_hash()[:16]:
        return str(last["flaky"])
    return ""


def evidence_flaky_lines() -> List[str]:
    f = current_gate_flaky()
    return [f"- Flaky gate: `{clean(f, 100)}` failed and then passed on unchanged code"] if f else []


def gate_fail(message: str, failed: str, warnings: List[str], **fields) -> None:
    """A gate failure: print why, remove the record of the last pass, write the run log line, exit 1."""
    print(message)
    with contextlib.suppress(FileNotFoundError):
        GATE_PASS.unlink()
    h = None if failed in NON_FLAKY_GATE_FAILS else workspace_hash()[:16]
    log_event("gate", result="fail", failed=failed, hash=h, **fields, warnings=warnings or None)
    sys.exit(1)


def gate_warnings(ref: str, cfg: dict, first: List[str]) -> tuple:
    """(warnings, risk matches) of the change: what a person looks at. A warning does not fail the gate."""
    warnings = first + test_changes(ref, cfg) + [text for _, _, text in spec_change_items(ref, cfg)][:20]
    oos = out_of_scope_files(ref)
    if oos:
        warnings.append(f"{len(oos)} file(s) changed outside the task scope: {', '.join(oos[:10])}")
    drift = base_drift()
    if drift and drift["behind"]:
        warnings.append(drift_line(drift))
    if cfg.get("max_changed_lines"):  # a change that is too large to review well: reported, a person decides
        files, changed, _ = change_size(ref)
        if changed > int(cfg["max_changed_lines"]):
            warnings.append(f"the change has {changed} lines in {files} files (limit {int(cfg['max_changed_lines'])}): split it")
    if cfg.get("max_complexity"):  # reported, not blocked: a person decides if the function must be split
        warnings += complexity_findings(ref, int(cfg["max_complexity"]))[:10]
    risk, risk_problems = risk_matches(ref, cfg)
    warnings += risk_problems + [risk_line(m) + ". A person reviews this change" for m in risk if not m["waived"]]
    return warnings, risk


def gate_blockers(ref: str, cfg: dict, risk: List[dict], warnings: List[str]) -> None:
    """Changes that do not pass without a person: a risk rule with `block`, a deleted test, a new skip marker,
    in the `append-only` mode a changed line of an existing test, and with `"specs"` a changed specification or a
    new proof escape.
    This runs before the commands and before the "unchanged" shortcut: no pass exists with these changes."""
    risk_blocked = [m for m in risk if m["block"] and not m["waived"]]
    if risk_blocked:  # the project decided that this type of change does not pass without a person
        gate_fail("gate FAILED: risk rules that need a person\n" + "\n".join(risk_line(m) for m in risk_blocked)
                  + "\nTell the user. A person reviews these lines and then runs: memory.py risk waive --rule "
                  + risk_blocked[0]["name"] + " --reason \"...\"", "risk rules", warnings, blocked=len(risk_blocked))
    blocked = blocked_test_changes(ref, cfg)
    if blocked:
        gate_fail("gate FAILED: test changes that need a person\n" + "\n".join(with_assertions(blocked[:20], ref))
                  + "\nRestore the file, or tell the user why it must change or go. A person who agrees adds the path to "
                  f"\"allowed_test_changes\" in {GATE.as_posix()} and commits it.", "test changes", warnings, blocked=len(blocked))
    spec_blocked = blocked_spec_changes(ref, cfg)
    if spec_blocked:  # the specification says what the code must do: an agent does not weaken it to pass the check
        gate_fail("gate FAILED: specification changes that need a person\n" + "\n".join(spec_blocked[:20])
                  + "\nRestore the specification and remove the escape, or tell the user why the specification must change."
                  f" A person who agrees adds the path to \"allowed_spec_changes\" in {GATE.as_posix()} and commits it.",
                  "spec changes", warnings, blocked=len(spec_blocked))


def gate_checks(ref: str, cfg: dict, warnings: List[str], t0: float) -> None:
    """The secret scan, then each command of the gate file. The first failure ends the gate."""
    limit, timeout = int(cfg.get("max_output", 3000)), int(cfg.get("timeout", 900))
    if cfg.get("secret_scan", True):  # before the project's commands: a secret in the change stops the gate
        found = scan_secrets(ref)
        if found:
            gate_fail("gate FAILED: secret scan\n" + "\n".join(found[:20])
                      + f"\nRemove the value and rotate it. A false alarm: put `{SECRET_ALLOW}` on the line.",
                      "secret scan", warnings, seconds=round(time.time() - t0, 1))
    for c in cfg.get("commands", []):
        timed_out = None
        try:
            r = run_shell(c, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=timeout, env=check_env())
            ok, out = r.returncode == 0, (r.stdout + r.stderr)
        except subprocess.TimeoutExpired:
            ok, out, timed_out = False, f"timeout after {timeout}s", True
        if not ok:
            gate_fail(f"gate FAILED: {c}\n" + out[-limit:], safe_cmd(c), warnings, timed_out=timed_out,
                      seconds=round(time.time() - t0, 1))
        print(f"gate ok: {c}")
    replay_status, replay_paths, replay_out = run_replay_base_tests(ref, cfg, limit, timeout)
    if replay_status == "fail":
        msg = "the tests of the base fail on this code: " + ", ".join(replay_paths[:10])
        if str(cfg.get("replay_base_tests") or "").lower() == "block":
            gate_fail(f"gate FAILED: {msg}" + (f"\n{replay_out}" if replay_out else ""), "base tests", warnings,
                      seconds=round(time.time() - t0, 1))
        warnings.append(msg)
        print(f"gate WARNING: {msg}")


def cmd_gate(a: argparse.Namespace) -> None:
    restored_warnings = restore_replay_backup()
    if ROOT.is_dir():
        ensure_gitignore(create=False)
    if not GATE.exists():
        for w in restored_warnings:
            print(f"gate WARNING: {w}")
        gate_no_check(f"no {GATE.as_posix()}", a.check)
    ref, ref_note, ref_warnings = resolve_gate_ref(a.ref)
    cfg, note = gate_config(ref)
    if not cfg.get("commands") and not cfg.get("allow_no_commands"):
        # `"allow_no_commands": true` is for a project that wants only the secret scan and the test guards
        gate_no_check(f"{GATE.as_posix()} has no commands", a.check)
    set_policy(cfg)
    if a.check:  # no command runs: did the gate pass for exactly this code? (the Stop hook asks this on a release)
        fresh = gate_fresh()
        print("gate: passed for this workspace" if fresh else "gate: no pass for this workspace")
        sys.exit(0 if fresh else 1)
    if ref_note:
        print(f"gate: {ref_note}")
    warnings, risk = gate_warnings(ref, cfg, restored_warnings + ref_warnings + ([note] if note else []))
    for w in with_assertions(warnings, ref):
        print(f"gate WARNING: {w}")
    for m in risk:
        if m["waived"]:
            print(f"gate: {risk_line(m)}")
    gate_blockers(ref, cfg, risk, warnings)
    wh = workspace_hash()
    if not a.force and pass_on_record(wh):
        print("gate: workspace unchanged since last pass — skipped")
        log_event("gate", result="skipped", warnings=warnings or None)
        return
    t0 = time.time()
    gate_checks(ref, cfg, warnings, t0)
    flaky = flaky_gate_command(wh)
    if flaky:
        print(f"gate WARNING: flaky check — `{flaky}` failed and then passed on unchanged code")
    GATE_PASS.write_text(wh + "\n", encoding="utf-8")
    log_event("gate", result="pass", commands=len(cfg.get("commands", [])), seconds=round(time.time() - t0, 1),
              hash=wh[:16], flaky=flaky or None, warnings=warnings or None)
    print("gate PASSED")


# ---------------------------------------------------------------- gated run (the gate without hooks)
RETRY_PROMPT = ("The completion gate failed after your last change. Fix the code so that the gate passes. "
                "Do not delete tests, do not skip tests and do not edit the gate file.\n\n"
                "Gate output:\n{gate}\n\nThe task was:\n{task}\n")


def cmd_gated_run(a: argparse.Namespace) -> None:
    """Run an agent command, then the gate; on a red gate give the output back to the agent. No hook is needed."""
    ensure()
    if not GATE.exists():
        die(f"no {GATE}: the run would have no check. Create it with {{\"commands\": [...]}}")
    task = Path(a.prompt_file).read_text(encoding="utf-8") if a.prompt_file else (a.prompt or "")
    if not task.strip():
        die("give the task with --prompt or --prompt-file")
    if a.retries < 0:
        die("--retries must be 0 or more")
    me = [sys.executable, str(Path(__file__).resolve())]
    prompt, cmd, rounds = task, a.agent_cmd, a.retries + 1
    for n in range(1, rounds + 1):
        print(f"gated-run: agent round {n} of at most {rounds}", flush=True)
        try:
            rc = run_shell(cmd, input=prompt.encode("utf-8"), timeout=a.timeout).returncode
        except subprocess.TimeoutExpired:
            rc = f"a timeout after {a.timeout}s"
        if rc != 0:
            print(f"gated-run: the agent command ended with {rc}", flush=True)
        g = subprocess.run(me + ["gate"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (g.stdout + g.stderr).strip()
        print(out, flush=True)
        if g.returncode == 0:
            log_event("gated-run", result="pass", rounds=n)
            print(f"gated-run: the gate passed after {n} agent round(s)")
            return
        prompt, cmd = RETRY_PROMPT.format(gate=out[-3000:], task=task), a.retry_cmd or a.agent_cmd
    log_event("gated-run", result="fail", rounds=rounds)
    print(f"gated-run: the gate still fails after {rounds} agent round(s). The work is not done.")
    sys.exit(1)
