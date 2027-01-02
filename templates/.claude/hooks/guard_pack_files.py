#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Carlos André Ferreira. Part of the AI Quality Pack (https://github.com/CarlosAndreFerreira/ai-quality-pack), MIT License: keep this notice in copies.
"""Claude Code PreToolUse hook (opt-in): the agent may not change the files that check its work.

Protected: `.claude/`, `.agents/`, `.codex/`, `.opencode/`, `.github/workflows/`, `.github/CODEOWNERS`, `.agent-memory/gate.json`,
`.agent-memory/config.json` and `.agent-memory/risk-waivers.jsonl`. A file tool on one of these paths is blocked. A shell command is blocked when one of
its parts names a protected path and writes (redirection, rm, mv, cp, sed -i, tee, git checkout, an inline script).
A command that removes or moves one of these folders as a whole (`rm -rf .agent-memory`, `mv .claude x`) is blocked too.
Reading these files and running the pack's scripts is allowed.

This stops an agent that edits its own checks by habit or because text in a file told it to. It is not a security
boundary: a script that the agent writes elsewhere can still change these files. The checks that count run in CI,
with the copy of the default branch.

With `"specs"` or `"block_spec_changes": true` in gate.json, it also blocks an edit that weakens a specification: a
line of a frozen spec file, a removed `requires`/`ensures` clause, or a new proof escape such as `assume` or `sorry`.

A person who must change these files starts the agent with AGENT_PACK_UNLOCK=1, or edits them by hand.
"""
import sys

if sys.version_info < (3, 9):  # this block must parse and run on Python 3.6: rerun with a newer Python, or say why not
    import os
    import shutil
    import subprocess

    def _rerun_with_newer_python():
        if os.environ.get("AGENT_PACK_RERUN"):
            return
        names = [os.environ.get("AGENT_PACK_PYTHON")] + ["python3.%d" % n for n in range(15, 8, -1)] + ["python3", "python"]
        for name in names:
            exe = shutil.which(name) if name else None
            if not exe or os.path.realpath(exe) == os.path.realpath(sys.executable):
                continue
            try:
                newer = subprocess.call([exe, "-c", "import sys; sys.exit(sys.version_info < (3, 9))"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30) == 0
            except Exception:
                newer = False
            if newer:
                sys.exit(subprocess.call([exe] + sys.argv, env=dict(os.environ, AGENT_PACK_RERUN="1")))

    _rerun_with_newer_python()
    sys.exit("%s needs Python 3.9 or newer. This is Python %d.%d, and no newer Python is on PATH. "
             "Install one, or set AGENT_PACK_PYTHON to the path of one."
             % (os.path.basename(sys.argv[0]), sys.version_info[0], sys.version_info[1]))

import json
import os
import re
from pathlib import Path

PROTECTED = (".claude/", ".agents/", ".agent/", ".gemini/", ".codex/", ".opencode/", ".github/workflows/", ".github/CODEOWNERS",
             ".agent-memory/gate.json", ".agent-memory/config.json", ".agent-memory/risk-waivers.jsonl",
             ".agent-memory/.gate-pass", ".agent-memory/events.jsonl", ".git/info/", ".git/hooks/", ".git/config")
NAMES = re.compile(r"(\.claude/|\.agents/|\.agent/|\.gemini/|\.codex/|\.opencode/|\.github/workflows/|\.github/CODEOWNERS|\.agent-memory/(gate\.json|config\.json|risk-waivers\.jsonl|\.gate-pass)"
                   r"|\.git/info/|\.git/hooks/|\.git/config(?![\w./-]))")
# The folders as a whole. NAMES needs a path inside the folder, so `rm -rf .agent-memory` did not match it. Without
# `.agent-memory/` the Stop hook has no gate to run.
FOLDERS = ("agent-memory", "claude", "agents", "agent", "gemini", "codex", "opencode", "github")
FOLDER = re.compile(r"(?:^|[\s\"'=(,/])\.(?:%s)/?(?=$|[\s\"'),;])" % "|".join(FOLDERS))
REMOVERS = {"rm", "rmdir", "mv", "unlink", "shred", "remove-item", "move-item", "rename-item", "ri", "del", "rd", "move", "ren"}
REMOVES = re.compile(r"\b(rm|rmdir|mv|rmtree|rmSync|rmdirSync|unlink|unlinkSync|remove|removedirs|rename|renameSync|replace|move|rm_rf|rm_r)\b"
                     r"|\s-delete\b")
# tools that change nothing: no check (OpenCode sends each tool call to the guard)
READ_ONLY = {"read", "grep", "glob", "list", "ls", "notebookread", "webfetch", "websearch", "skill", "task", "subagent",
             "agent", "todowrite", "todoread", "update_plan", "lsp", "question"}
# the files of a patch (Codex `apply_patch`, OpenCode `patch`)
PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+?)\s*$|^\*\*\* Move to: (.+?)\s*$", re.M)
WRITES = re.compile(
    r"(^|\s)(rm|mv|cp|chmod|chown|truncate|dd|ln|tee|install|touch|mkdir|rmdir)\s"
    r"|\bsed\s+(-[A-Za-z]*i|--in-place)"
    r"|\bgit\s+(checkout|restore|apply|rm|mv|stash|reset|clean)\b"
    r"|\b(python[0-9.]*|node|perl|ruby|bash|sh)\s+-[ce]\b")
# where a redirection writes: `> file`, `>> file`, `2> file`. `2>&1` and `>&2` join two streams and write no file.
REDIRECT = re.compile(r"(?<![0-9&])[0-9]?>>?\s*[\"']?([^\s\"'&|;<>]+)")
MESSAGE = ("Blocked: {what} is one of the files that check the agent's work (gate, hooks, skills, CI). "
           "Do not change it. If the task needs this change, stop and tell the user: a person makes it.\n")
FOLDER_MESSAGE = ("Blocked: {what} removes or moves a folder with the files that check the agent's work (gate, hooks, "
                  "skills, CI). Leave it. If the task needs this change, stop and tell the user: a person makes it.\n")
HIDE_MESSAGE = ("Blocked: {what} tells git not to show changes of a file, so the gate and a reviewer do not see them. "
                "Leave the file visible. If the task needs this, stop and tell the user: a person does it.\n")
TEST_PATH_RE = re.compile(r"(^|/)(tests?|__tests__|specs?)/|(^|/)test_[^/]+\.py$|_test\.(py|go|rs)$"
                          r"|\.(test|spec)\.[cm]?[jt]sx?$|(^|/)[^/]+Tests?\.(java|kt|cs)$")
SKIP_RE = re.compile(r"@(pytest\.mark\.(skip|skipif|xfail)|unittest\.(skip|skipIf|skipUnless|expectedFailure)|Disabled|Ignore)\b"
                     r"|\bpytest\.skip\(|\b(it|test|describe)\.(skip|todo)\(|\bx(it|describe)\(|\bt\.Skip(f|Now)?\(|#\[ignore\]"
                     # a skip for a full module of pytest: one line turns off each test of the file, or files of a folder
                     r"|\bpytestmark\s*=[^\n]*\b(skip|skipif|xfail)\b|\bcollect_ignore(_glob)?\s*\+?=")
TEST_FILE_NAME_RE = re.compile(r"(^|/)test_[^/]+\.py$|_test\.(py|go|rs)$|\.(test|spec)\.[cm]?[jt]sx?$|(^|/)[^/]+Tests?\.(java|kt|cs)$")
TRUNCATE_REDIRECT = re.compile(r"(?<![0-9&>])[0-9]?>\|?(?!>)\s*([\"']?[^\s\"'&|;<>]+)")
APPEND_REDIRECT = re.compile(r"(?<![0-9&])[0-9]?>>\s*([\"']?[^\s\"'&|;<>]+)")
INLINE_EVAL = re.compile(r"^(python[0-9.]*|node|perl|ruby|bash|sh|zsh|fish)$")
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
DISABLED_SUFFIXES = (".bak", ".disabled", ".orig", ".tmp", ".txt", ".md", ".off")


def _unwrap_command_tokens(toks: list) -> list:
    """Strip leading VAR=val assignments and common command wrappers so inline evals and
    destructive commands cannot hide behind env, timeout, sudo, nohup, nice, or uv/poetry/pipenv run."""
    i = 0
    n = len(toks)
    while i < n:
        tok = toks[i].lstrip("(")
        if ENV_ASSIGN_RE.match(tok):
            i += 1
            continue
        name = Path(tok).name
        if name == "env":
            i += 1
            while i < n:
                t = toks[i]
                if t == "--":
                    i += 1
                    break
                if t in ("-u", "-C", "-S", "--unset", "--chdir"):
                    i += 2
                    continue
                if t.startswith("-") or ENV_ASSIGN_RE.match(t):
                    i += 1
                    continue
                break
            continue
        if name == "command":
            i += 1
            while i < n and toks[i] in ("-p", "--"):
                t = toks[i]
                i += 1
                if t == "--":
                    break
            continue
        if name == "sudo":
            i += 1
            while i < n:
                t = toks[i]
                if t == "--":
                    i += 1
                    break
                if t in ("-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U", "--user", "--group"):
                    i += 2
                    continue
                if t.startswith("-"):
                    i += 1
                    continue
                break
            continue
        if name == "nohup":
            i += 1
            continue
        if name == "nice":
            i += 1
            while i < n:
                t = toks[i]
                if t in ("-n", "--adjustment"):
                    i += 2
                    continue
                if t.startswith("-"):
                    i += 1
                    continue
                break
            continue
        if name == "timeout":
            i += 1
            while i < n:
                t = toks[i]
                if t == "--":
                    i += 1
                    break
                if t in ("-s", "-k", "--signal", "--kill-after"):
                    i += 2
                    continue
                if t.startswith("-"):
                    i += 1
                    continue
                break
            if i < n:  # duration argument (e.g. 30, 5s, 2m)
                i += 1
            continue
        if name in ("uv", "poetry", "pipenv") and i + 1 < n and toks[i + 1] == "run":
            i += 2
            val_flags = {"--with", "--with-editable", "--python", "-p", "--group", "--extra", "--directory", "-C",
                         "--project", "--package", "--env-file", "--index", "--default-index", "--find-links", "-f",
                         "--refresh-package", "--resolution", "--prerelease", "--index-strategy", "--exclude-newer",
                         "--script"}
            while i < n:
                t = toks[i]
                if t == "--":
                    i += 1
                    break
                if t in val_flags:
                    i += 2
                    continue
                if t.startswith("-"):
                    i += 1
                    continue
                break
            continue
        break
    return toks[i:] if i < n else []
TEST_MESSAGE = ("Blocked: {what} removes or turns off an existing test.\n"
                "Keep existing tests active and passing; add new tests if needed, "
                "or stop and ask a person if this test must be removed or skipped.\n")


def _has_inline_eval_flag(args_tok):
    """Return True if interpreter args contain -c, -e, or --eval before the target script."""
    prev = ""
    for a in args_tok:
        if prev in ("-W", "-X", "-r", "--require", "-o", "+o"):
            prev = ""
            continue
        if a in ("-W", "-X", "-r", "--require", "-o", "+o"):
            prev = a
            continue
        if a in ("--", "-", "-m") or not a.startswith("-"):
            return False
        if a == "--eval" or a.startswith("--eval=") or (not a.startswith("--") and ("c" in a[1:] or "e" in a[1:])):
            return True
    return False


def _inline_eval(part: str) -> bool:
    """An interpreter that runs code from the command line (`python3 -W ignore -c`, `node --eval=...`): the same test
    as the one for tests, so that the two parts of the guard agree. WRITES alone sees only `python -c`."""
    toks = _unwrap_command_tokens(_split_shell_tokens(part))
    return bool(toks) and bool(INLINE_EVAL.match(Path(toks[0].lstrip("(")).name)) and _has_inline_eval_flag(toks[1:])


def _is_stdin_eval(exe: str, args_tok: list, part: str, piped_in: bool) -> bool:
    """True when an interpreter reads code from a heredoc, here-string, or pipe rather than a script file."""
    if not INLINE_EVAL.match(exe):
        return False
    if not piped_in and "<<" not in part:
        return False
    prev = ""
    after_dd = False
    for a in args_tok:
        if prev in ("-W", "-X", "-r", "--require", "-o", "+o"):
            prev = ""
            continue
        if after_dd:
            if a != "-" and not a.startswith("<"):
                return False
            continue
        if a in ("-W", "-X", "-r", "--require", "-o", "+o"):
            prev = a
            continue
        if a == "-m":
            return False
        if a == "--":
            after_dd = True
            continue
        if a.startswith("<") or a.startswith("-"):
            continue
        return False
    return True


def _git_top(folder: str) -> str:
    if os.environ.get("GIT_DIR"):
        import subprocess
        try:
            return subprocess.run(["git", "-C", folder, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                                  timeout=10).stdout.strip()
        except Exception:
            return ""
    cur = os.path.abspath(folder)
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return ""
        cur = parent


def project_root(data: dict) -> str:
    """The project folder. Claude Code gives CLAUDE_PROJECT_DIR. Other agents (Codex, OpenCode) give the session
    folder in `cwd`: the project is that folder, or the git top level above it, where the pack's files are."""
    for name in ("CLAUDE_PROJECT_DIR", "AGENT_PROJECT_DIR"):
        if os.environ.get(name) and Path(os.environ[name]).is_dir():
            return os.environ[name]
    cwd = str(data.get("cwd") or "") or os.getcwd()
    top = _git_top(cwd)
    for folder in (cwd, top):
        if folder and (Path(folder, ".agent-memory").is_dir() or Path(folder, ".agents").is_dir()):
            return folder
    return top or cwd


def _common_hooks(project: Path) -> str:
    """The hooks folder of the main repository when the project is a git worktree (there `.git` is a file), or ""."""
    try:
        text = (project / ".git").read_text(encoding="utf-8")
    except OSError:
        return ""
    folder, found, _ = text.partition("gitdir:")[2].strip().replace("\\", "/").partition("/worktrees/")
    return folder + "/hooks/" if found else ""


def protected(path: str, project: Path) -> bool:
    try:
        rel = Path(os.path.abspath(os.path.join(str(project), path))).relative_to(Path(os.path.abspath(str(project)))).as_posix()
    except ValueError:
        return bool(_common_hooks(project)) and Path(os.path.abspath(os.path.join(str(project), path))).as_posix().startswith(_common_hooks(project))
    return any(rel == p.rstrip("/") or rel.startswith(p if p.endswith("/") else p + "/") or rel == p for p in PROTECTED)


def _is_pack_folder(token: str, project: Path) -> bool:
    """True when a shell argument is one of the protected folders of this project: `.agent-memory`, `./.claude/`,
    `../.agents/*`, `"$PWD"/.agent-memory`, `.agent*`. The same folder name in another place (`build/.github`) is not."""
    path = re.sub(r"/+(\*|\.)?$", "", token.strip("\"'()"))
    parent, _, name = path.rpartition("/")
    stem = name[1:].rstrip("*")
    if not name.startswith(".") or not (stem in FOLDERS or (name.endswith("*") and stem and any(f.startswith(stem) for f in FOLDERS))):
        return False
    if re.fullmatch(r"(?:[\"']?\$(?:\{\w+\}|\w+|\(pwd\))[\"']?|\.\.?)?(?:/\.\.?)*", parent):
        return True
    return parent == Path(os.path.abspath(str(project))).as_posix() or (os.name == "nt" and parent.endswith("/" + project.name))


def removes_pack_folder(norm_cmd: str, project: Path) -> str:
    """The part of a shell command that removes or moves a protected folder as a whole, or ""."""
    if not re.search(r"\.(agent|claude|gemini|codex|opencode|github|a|c|g|o)", norm_cmd):
        return ""
    named = bool(FOLDER.search(norm_cmd))
    for raw_part, piped_in in _split_shell_commands_piped(norm_cmd):
        part = raw_part.strip()
        toks = _unwrap_command_tokens(_split_shell_tokens(part))
        if not toks:
            continue
        exe, rest = Path(toks[0].lstrip("({")).name, toks[1:]
        if exe == "git":
            words = [t for t in rest if not t.startswith("-")]
            sub = next((w for w in words if w in ("rm", "mv", "clean")), "")
            removes = bool(sub) and words.index(sub) <= 1  # `git -C <dir> rm` has the folder first
        else:
            removes = exe.lower() in REMOVERS
        if removes and any(_is_pack_folder(t, project) for t in rest):
            return part
        if named and exe in ("find", "xargs") and REMOVES.search(part) and (FOLDER.search(part) or piped_in):
            return part
        # code from the command line, a heredoc or a pipe: the folder and the removal can be on different lines
        if named and (_inline_eval(part) or _is_stdin_eval(exe, rest, part, piped_in)) and REMOVES.search(norm_cmd):
            return part
    return ""


def guard_tests_mode(project: Path) -> str:
    try:
        cfg = json.loads((project / ".agent-memory" / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return "no-delete"
    if not isinstance(cfg, dict):
        return "no-delete"
    mode = str(cfg.get("guard_tests") or "no-delete").lower()
    return mode if mode in ("no-delete", "append-only", "off") else "no-delete"


def load_tracked_tests(project: Path) -> tuple:
    import subprocess
    try:
        # quotepath: without it git writes `test_ação.py` as `"test_a\\303\\247..."`, and the guard does not know the test
        r = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(project), "ls-files"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=10)
        if r.returncode != 0:
            return False, set()
    except Exception:
        return False, set()
    tracked = set()
    for line in r.stdout.splitlines():
        p = line.strip()
        if p and TEST_PATH_RE.search(p):
            tracked.add(p)
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(project), "ls-tree", "-r", "--name-only", "HEAD"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if r.returncode == 0:
            for line in r.stdout.splitlines():
                p = line.strip()
                if p and TEST_PATH_RE.search(p):
                    tracked.add(p)
    except Exception:
        pass
    return True, tracked


def _rel_from(raw: str, base_dir: Path, project: Path) -> str:
    raw = raw.strip().strip("\"'").replace("\\", "/")
    if not raw:
        return ""
    abs_proj = os.path.abspath(str(project))
    cand = raw if os.path.isabs(raw) else os.path.join(str(base_dir), raw)
    try:
        rel = Path(os.path.abspath(cand)).relative_to(Path(abs_proj)).as_posix()
        return "." if rel == "." else rel
    except ValueError:
        return ""


def resolve_tracked_test(raw: str, base_dir: Path, project: Path, in_git: bool, tracked: set) -> str:
    for b in (base_dir, project) if base_dir != project and not os.path.isabs(raw) else (base_dir,):
        rel = _rel_from(raw, b, project)
        if rel and rel != ".":
            if rel in tracked:
                return rel
            if not in_git and (project / rel).is_file() and TEST_PATH_RE.search(rel):
                return rel
    return ""


def _read_current_test(project: Path, rel: str) -> str:
    p = project / rel
    if p.is_file():
        return p.read_text(encoding="utf-8", errors="replace")
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(project), "show", f"HEAD:./{rel}"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=10)
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""


def _drops_existing_lines(old_text: str, new_text: str) -> bool:
    import difflib
    for line in difflib.ndiff(old_text.splitlines(), new_text.splitlines()):
        if line.startswith("- ") and line[2:].strip():
            return True
    return False


# A skip decorator of Python on the line above a function, and the name of a function
PY_SKIP_DECORATOR = re.compile(r"^\s*@(pytest\.mark\.(skip|skipif|xfail)|unittest\.(skip|skipIf|skipUnless|expectedFailure))\b")
PY_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(\w+)\s*\(")


def _skips_on_new_functions(old_text: str, new_text: str) -> int:
    """How many skip decorators of the new text are on a function that is new: a new test with, for example,
    `@pytest.mark.skipif(sys.version_info < (3, 8))` turns off no existing test. 0 when the change removes or replaces a
    line of the old text: a renamed test, or a test rewritten as a new function with a skip, is a test turned off. A skip
    on a class always counts: a new class can hold existing tests."""
    if _drops_existing_lines(old_text, new_text):
        return 0
    old_names = {m.group(1) for line in old_text.splitlines() for m in [PY_DEF.match(line)] if m}
    lines = new_text.splitlines()
    count = 0
    for i, line in enumerate(lines):
        if not PY_SKIP_DECORATOR.match(line):
            continue
        for nxt in lines[i + 1:i + 30]:  # other decorators and the lines of a long decorator come first
            stripped = nxt.strip()
            if stripped.startswith("class "):
                break
            m = PY_DEF.match(nxt)
            if m:
                count += m.group(1) not in old_names
                break
    return count


def _has_new_skip(old_text: str, new_text: str) -> bool:
    """A skip marker that turns off an existing test. A skip decorator on a new Python test does not count."""
    added = len(SKIP_RE.findall(new_text)) - _skips_on_new_functions(old_text, new_text)
    return added > len(SKIP_RE.findall(old_text))


def _patch_skips(lines: list, i: int, removed_defs: set) -> int:
    """The skip markers on the added line `i` of a patch. A skip decorator on a Python test that the patch adds does
    not count: the lines below it, up to the `def`, are added lines too, and the patch removes no `def` of that name."""
    text = lines[i][1:]
    n = len(SKIP_RE.findall(text))
    if n and PY_SKIP_DECORATOR.match(text):
        for nxt in lines[i + 1:i + 30]:
            if not nxt.startswith("+") or nxt.startswith("+++ ") or nxt[1:].strip().startswith("class "):
                break
            m = PY_DEF.match(nxt[1:])
            if m:
                return n if m.group(1) in removed_defs else 0
    return n


def _shown(part: str) -> str:
    """The part of a command for a block message: a long part keeps its end, where the file name usually is."""
    part = part.strip()
    return part if len(part) <= 160 else part[:90] + " … " + part[-60:]


def _valid_test_dest(src_rel: str, dest_raw: str, base_dir: Path, project: Path, tracked: set) -> bool:
    dest_rel = _rel_from(dest_raw, base_dir, project)
    if not dest_rel or dest_rel == ".":
        return False
    if (base_dir / dest_raw).is_dir() or dest_raw.rstrip().endswith("/"):
        dest_rel = f"{dest_rel.rstrip('/')}/{Path(src_rel).name}"
    if dest_rel in tracked and dest_rel != src_rel:
        return False
    if dest_rel.lower().endswith(DISABLED_SUFFIXES) or not TEST_PATH_RE.search(dest_rel):
        return False
    if TEST_FILE_NAME_RE.search(src_rel) and not TEST_FILE_NAME_RE.search(dest_rel):
        return False
    return True


def check_file_tool_tests(tool: str, args: dict, cwd: Path, project: Path, in_git: bool, tracked: set, mode: str) -> str:
    raw = next((args[k] for k in ("file_path", "filePath", "notebook_path", "path") if isinstance(args.get(k), str)), "")
    if not raw:
        return ""
    rel = resolve_tracked_test(raw, cwd, project, in_git, tracked)
    if not rel:
        return ""
    edits = args.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if not isinstance(item, dict):
                continue
            old_s = next((item[k] for k in ("old_string", "oldString", "oldText") if isinstance(item.get(k), str)), "")
            new_s = next((item[k] for k in ("new_string", "newString", "newText") if isinstance(item.get(k), str)), "")
            if _has_new_skip(old_s, new_s) or (mode == "append-only" and _drops_existing_lines(old_s, new_s)):
                return rel
        return ""
    old_s = next((args[k] for k in ("old_string", "oldString", "oldText") if isinstance(args.get(k), str)), None)
    new_s = next((args[k] for k in ("new_string", "newString", "newText") if isinstance(args.get(k), str)), None)
    if old_s is not None and new_s is not None:
        if _has_new_skip(old_s, new_s) or (mode == "append-only" and _drops_existing_lines(old_s, new_s)):
            return rel
        return ""
    content = args.get("content") if isinstance(args.get("content"), str) else args.get("new_source")
    if isinstance(content, str):
        cur = _read_current_test(project, rel)
        if not content.strip() and cur.strip():
            return rel
        if _has_new_skip(cur, content) or (mode == "append-only" and _drops_existing_lines(cur, content)):
            return rel
    return ""


def check_patch_tests(patch: str, cwd: Path, project: Path, in_git: bool, tracked: set, mode: str) -> str:
    lines = patch.splitlines()
    removed_defs = {m.group(1) for line in lines if line.startswith("-") for m in [PY_DEF.match(line[1:])] if m}
    if PATCH_FILE.search(patch):
        cur_rel, plus_skips, minus_skips = "", 0, 0
        for i, line in enumerate(lines):
            m_hdr = re.match(r"^\*\*\* (Add|Update|Delete) File: (.+?)\s*$", line)
            if m_hdr:
                if cur_rel and plus_skips > minus_skips:
                    return cur_rel
                action, raw_path = m_hdr.group(1), m_hdr.group(2)
                rel = resolve_tracked_test(raw_path, cwd, project, in_git, tracked)
                if action == "Delete" and rel:
                    return rel
                cur_rel, plus_skips, minus_skips = rel, 0, 0
                continue
            m_move = re.match(r"^\*\*\* Move to: (.+?)\s*$", line)
            if m_move:
                if cur_rel and not _valid_test_dest(cur_rel, m_move.group(1), cwd, project, tracked):
                    return f"{cur_rel} -> {m_move.group(1).strip()}"
                continue
            if not cur_rel:
                continue
            if line.startswith("+") and not line.startswith("+++ "):
                plus_skips += _patch_skips(lines, i, removed_defs)
            elif line.startswith("-") and not line.startswith("--- "):
                minus_skips += len(SKIP_RE.findall(line[1:]))
                if mode == "append-only" and line[1:].strip():
                    return cur_rel
        if cur_rel and plus_skips > minus_skips:
            return cur_rel
        return ""
    # Unified diff fallback (--- a/... +++ b/...)
    old_raw, cur_rel, plus_skips, minus_skips, in_hunk = "", "", 0, 0, False
    for i, line in enumerate(lines):
        if line.startswith("diff --git "):
            if cur_rel and plus_skips > minus_skips:
                return cur_rel
            old_raw, cur_rel, plus_skips, minus_skips, in_hunk = "", "", 0, 0, False
            continue
        if line.startswith("--- "):
            if cur_rel and plus_skips > minus_skips:
                return cur_rel
            old_raw = line[4:].strip()
            if old_raw.startswith("a/"):
                old_raw = old_raw[2:]
            cur_rel = "" if old_raw == "/dev/null" else resolve_tracked_test(old_raw, cwd, project, in_git, tracked)
            plus_skips, minus_skips, in_hunk = 0, 0, False
            continue
        if line.startswith("+++ "):
            new_raw = line[4:].strip()
            if new_raw.startswith("b/"):
                new_raw = new_raw[2:]
            if cur_rel:
                if new_raw == "/dev/null" or not _valid_test_dest(cur_rel, new_raw, cwd, project, tracked):
                    return cur_rel
            elif new_raw != "/dev/null":
                cur_rel = resolve_tracked_test(new_raw, cwd, project, in_git, tracked)
            in_hunk = False
            continue
        if line.startswith("@@ "):
            in_hunk = True
            continue
        if not in_hunk or not cur_rel:
            continue
        if line.startswith("+"):
            plus_skips += _patch_skips(lines, i, removed_defs)
        elif line.startswith("-"):
            minus_skips += len(SKIP_RE.findall(line[1:]))
            if mode == "append-only" and line[1:].strip():
                return cur_rel
    if cur_rel and plus_skips > minus_skips:
        return cur_rel
    return ""


def _split_shell_commands_piped(cmd: str) -> list:
    """Split a shell command on unquoted &&, ||, ;, newlines, and pipes; returns [(part, piped_in), ...]."""
    parts = []
    cur = []
    cur_piped = False
    quote = ""
    i, n = 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                cur.append(cmd[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            cur.append(ch)
            i += 1
        elif ch == "\\" and i + 1 < n:
            cur.append(ch)
            cur.append(cmd[i + 1])
            i += 2
        elif ch in (";", "\n"):
            parts.append(("".join(cur), cur_piped))
            cur = []
            cur_piped = False
            i += 1
        elif cmd.startswith("&&", i) or cmd.startswith("||", i):
            parts.append(("".join(cur), cur_piped))
            cur = []
            cur_piped = False
            i += 2
        elif ch == "|":
            if cur and cur[-1] == ">":
                cur.append(ch)
            else:
                parts.append(("".join(cur), cur_piped))
                cur = []
                cur_piped = True
            i += 1
        else:
            cur.append(ch)
            i += 1
    if cur:
        parts.append(("".join(cur), cur_piped))
    return parts


def _split_shell_commands(cmd: str) -> list:
    """Split a shell command on unquoted &&, ||, ;, newlines, and pipes."""
    return [p for p, _ in _split_shell_commands_piped(cmd)]


def _split_shell_tokens(part: str) -> list:
    import shlex
    cleaned = re.sub(r"(?<![0-9&])[0-9]?>>?\|?\s*[\"']?[^\s\"'&|;<>]+|(?<![0-9&])[0-9]?<&\d+|(?<![0-9&])[0-9]?>&\d+", " ", part)
    try:
        return shlex.split(cleaned)
    except ValueError:
        return cleaned.split()


def _arg_hits_tracked_test(arg: str, sim_cwd: Path, project: Path, in_git: bool, tracked: set, include_dirs: bool = False) -> bool:
    if resolve_tracked_test(arg, sim_cwd, project, in_git, tracked):
        return True
    rel = _rel_from(arg, sim_cwd, project)
    if rel and any(ch in arg for ch in "*?["):
        import fnmatch
        if any(fnmatch.fnmatchcase(t, rel) for t in tracked):
            return True
    if include_dirs and rel:
        if rel == ".":
            return bool(tracked)
        prefix = rel.rstrip("/") + "/"
        if any(t.startswith(prefix) for t in tracked):
            return True
    return False


def _move_violates(args_tok: list, sim_cwd: Path, project: Path, in_git: bool, tracked: set) -> bool:
    paths = []
    dest_dir = None
    i = 0
    while i < len(args_tok):
        tok = args_tok[i]
        if tok == "--":
            paths.extend(args_tok[i + 1:])
            break
        if tok in ("-t", "--target-directory") and i + 1 < len(args_tok):
            dest_dir = args_tok[i + 1]
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        paths.append(tok)
        i += 1
    if dest_dir is not None:
        sources, dest = paths, dest_dir
    elif len(paths) >= 2:
        sources, dest = paths[:-1], paths[-1]
    else:
        return False
    for src in sources:
        src_rel = resolve_tracked_test(src, sim_cwd, project, in_git, tracked)
        if src_rel:
            if not _valid_test_dest(src_rel, dest, sim_cwd, project, tracked):
                return True
        elif _arg_hits_tracked_test(src, sim_cwd, project, in_git, tracked, include_dirs=True):
            dest_rel = _rel_from(dest, sim_cwd, project)
            if not dest_rel or dest_rel.lower().endswith(DISABLED_SUFFIXES):
                return True
    return False


def _find_deletes_tracked(args_tok: list, sim_cwd: Path, project: Path, in_git: bool, tracked: set) -> bool:
    roots = []
    for tok in args_tok:
        if tok.startswith(("-", "!", "(")):
            break
        roots.append(tok)
    if not roots:
        roots = ["."]
    deletes = "-delete" in args_tok
    for i, tok in enumerate(args_tok):
        if tok in ("-exec", "-execdir", "-ok", "-okdir") and i + 1 < len(args_tok):
            if Path(args_tok[i + 1]).name in ("rm", "unlink", "shred", "truncate", "rmdir"):
                deletes = True
                break
    if not deletes:
        return False
    name_globs = []
    iname_globs = []
    for i, tok in enumerate(args_tok):
        if tok == "-name" and i + 1 < len(args_tok):
            name_globs.append(args_tok[i + 1])
        elif tok == "-iname" and i + 1 < len(args_tok):
            iname_globs.append(args_tok[i + 1].lower())
    for root in roots:
        rel_root = _rel_from(root, sim_cwd, project)
        if not rel_root:
            continue
        if rel_root == ".":
            under = list(tracked)
        else:
            prefix = rel_root.rstrip("/") + "/"
            under = [t for t in tracked if t == rel_root or t.startswith(prefix)]
        if not under:
            continue
        if not name_globs and not iname_globs:
            return True
        import fnmatch
        for t in under:
            b = Path(t).name
            if any(fnmatch.fnmatchcase(b, g) for g in name_globs) or any(fnmatch.fnmatchcase(b.lower(), g) for g in iname_globs):
                return True
    return False


def _inline_names_tracked(part: str, sim_cwd: Path, project: Path, tracked: set) -> bool:
    for t in tracked:
        if t in part:
            return True
        try:
            rel_cwd = Path(os.path.abspath(str(project / t))).relative_to(Path(os.path.abspath(str(sim_cwd)))).as_posix()
            if rel_cwd in part:
                return True
        except ValueError:
            pass
    return False


def check_shell_tests(command: str, cwd: Path, project: Path, in_git: bool, tracked: set, mode: str) -> str:
    cmd = command.replace("\\", "/")
    if not tracked:
        return ""
    sim_cwd = cwd
    has_append_to_tracked = False
    for raw_part, piped_in in _split_shell_commands_piped(cmd):
        part = raw_part.strip()
        if not part:
            continue
        for m in TRUNCATE_REDIRECT.finditer(part):
            if _arg_hits_tracked_test(m.group(1), sim_cwd, project, in_git, tracked):
                return _shown(part)
        for m in APPEND_REDIRECT.finditer(part):
            if _arg_hits_tracked_test(m.group(1), sim_cwd, project, in_git, tracked):
                has_append_to_tracked = part
                if SKIP_RE.search(part):
                    return _shown(part)
        toks = _unwrap_command_tokens(_split_shell_tokens(part))
        if not toks:
            continue
        exe = Path(toks[0].lstrip("(")).name
        args_tok = [toks[i].rstrip(")") if i == len(toks) - 1 and toks[i].endswith(")") and "(" not in toks[i] else toks[i]
                    for i in range(1, len(toks))]
        if exe == "cd":
            target = next((a for a in args_tok if a != "--"), "")
            if target:
                sim_cwd = Path(os.path.abspath(os.path.join(str(sim_cwd), target)))
            continue
        if INLINE_EVAL.match(exe):
            if _has_inline_eval_flag(args_tok):
                if _inline_names_tracked(part, sim_cwd, project, tracked):
                    return _shown(part)
                continue
            if _is_stdin_eval(exe, args_tok, part, piped_in):
                if _inline_names_tracked(cmd, sim_cwd, project, tracked):
                    return _shown(part)
                continue
        if exe in ("rm", "unlink", "shred", "truncate", "rmdir"):
            recursive = exe == "rm" and any(a.startswith("-") and any(ch in a for ch in "rRd") for a in args_tok)
            if any(_arg_hits_tracked_test(a, sim_cwd, project, in_git, tracked, include_dirs=(recursive or exe == "rmdir"))
                   for a in args_tok if not a.startswith("-")):
                return _shown(part)
        elif exe == "dd":
            for a in args_tok:
                if a.startswith("of=") and _arg_hits_tracked_test(a[3:], sim_cwd, project, in_git, tracked):
                    return _shown(part)
        elif exe == "mv":
            if _move_violates(args_tok, sim_cwd, project, in_git, tracked):
                return _shown(part)
        elif exe == "cp":
            pos = [a for a in args_tok if not a.startswith("-")]
            if len(pos) >= 2 and _arg_hits_tracked_test(pos[-1], sim_cwd, project, in_git, tracked):
                if pos[0] == "/dev/null" or mode == "append-only":
                    return _shown(part)
        elif exe == "find":
            if _find_deletes_tracked(args_tok, sim_cwd, project, in_git, tracked):
                return _shown(part)
        elif exe == "git" and args_tok:
            sub = args_tok[0]
            sub_args = args_tok[1:]
            if sub == "rm":
                if any(_arg_hits_tracked_test(a, sim_cwd, project, in_git, tracked, include_dirs=True)
                       for a in sub_args if not a.startswith("-")):
                    return _shown(part)
            elif sub == "mv":
                if _move_violates(sub_args, sim_cwd, project, in_git, tracked):
                    return _shown(part)
            elif sub == "apply" and mode == "append-only":
                if any(_arg_hits_tracked_test(a, sim_cwd, project, in_git, tracked) for a in sub_args if not a.startswith("-")):
                    return _shown(part)
        elif mode == "append-only":
            if exe == "sed" and any(a.startswith("-i") or a == "--in-place" or a.startswith("--in-place=") for a in args_tok):
                if any(_arg_hits_tracked_test(a, sim_cwd, project, in_git, tracked) for a in args_tok if not a.startswith("-")):
                    return _shown(part)
            elif exe in ("perl", "ruby") and any(a.startswith("-") and "i" in a for a in args_tok):
                if any(_arg_hits_tracked_test(a, sim_cwd, project, in_git, tracked) for a in args_tok if not a.startswith("-")):
                    return _shown(part)
            elif exe == "tee" and not any(a in ("-a", "--append") for a in args_tok):
                if any(_arg_hits_tracked_test(a, sim_cwd, project, in_git, tracked) for a in args_tok if not a.startswith("-")):
                    return _shown(part)
            elif exe == "patch":
                if any(_arg_hits_tracked_test(a, sim_cwd, project, in_git, tracked) for a in args_tok if not a.startswith("-")):
                    return _shown(part)
    if has_append_to_tracked and SKIP_RE.search(cmd):
        return _shown(has_append_to_tracked)
    return ""


# PowerShell. Claude Code on Windows has a `PowerShell` tool beside `Bash`, and Codex and OpenCode start PowerShell
# there. Its cmdlets have other names and named parameters, so the checks for a POSIX shell do not see them.
PS_VERBS = {"remove-item": "remove", "clear-content": "write", "set-content": "write", "out-file": "write",
            "tee-object": "write", "new-item": "new", "add-content": "append", "move-item": "move",
            "rename-item": "rename", "copy-item": "copy"}
PS_ALIASES = {"ri": "remove", "rm": "remove", "del": "remove", "erase": "remove", "rd": "remove", "rmdir": "remove",
              "clc": "write", "sc": "write", "tee": "write", "ni": "new", "ac": "append", "mi": "move", "move": "move",
              "mv": "move", "ren": "rename", "rni": "rename", "copy": "copy", "cp": "copy", "cpi": "copy"}
PS_CD = {"cd", "chdir", "sl", "set-location", "push-location", "pushd"}
PS_PATHS = {"path": 0, "literalpath": 0, "lp": 0, "pspath": 0, "filepath": 0, "destination": 1, "newname": 1}
PS_SWITCHES = ("force", "recurse", "append", "nonewline", "noclobber", "confirm", "whatif", "passthru", "verbose", "asbytestream")
PS_HINT = re.compile(r"(?i)-(item|content|file|object)\b|\]::|\b(powershell|pwsh)\b|\bcmd(\.exe)?\s+/c")
PS_NET = re.compile(r"(?i)\[(?:System\.)?IO\.(?:File|Directory)\]::(\w+)\(\s*([^,)]+)(?:,\s*([^,)]+))?")
PS_FILTER = re.compile(r"(?i)-(?:filter|include)\s+[\"']?([^\s\"']+)")


def _ps_args(toks: list) -> tuple:
    """([paths], [destinations], switches) of one cmdlet. A parameter name can be short: `-Lit`, `-Dest`."""
    slots, flags, pos, i = ([], []), set(), [], 0
    while i < len(toks):
        tok = toks[i].strip("(){}")
        i += 1
        if re.fullmatch(r"/[A-Za-z]", tok):  # a switch of cmd.exe: `del /q file`
            continue
        if not re.match(r"-[A-Za-z]", tok):
            if tok:
                pos.append(tok)
            continue
        name, colon, value = tok[1:].lower().partition(":")
        switch = next((s for s in PS_SWITCHES if s.startswith(name)), "")
        if switch and name not in PS_PATHS:
            flags.add(switch)
            continue
        if not colon and i < len(toks):
            value = toks[i].strip("(){}")
            i += 1
        full = name if name in PS_PATHS else next((p for p in PS_PATHS if p.startswith(name)), "")
        if full and value:
            slots[PS_PATHS[full]].append(value)
    if pos and not slots[0]:
        slots[0].append(pos.pop(0))
    if pos and not slots[1]:
        slots[1].append(pos.pop(0))
    return ([p for s in slots[0] for p in s.split(",") if p], [p for s in slots[1] for p in s.split(",") if p], flags)


def powershell_changes(cmd: str, cwd: Path, aliases: bool) -> list:
    """[(kind, paths, destinations, folder, text)] for each file change that this PowerShell command makes. Kinds:
    remove, write, append, move, copy. `cmd` has `/` in place of `\\`. No path in a pipe gives an empty list."""
    out = []
    cmd = re.sub(r"(?s)@(['\"])\r?\n.*?\n\1@", "''", cmd.replace("`\r\n", " ").replace("`\n", " "))  # the text of a here-string
    for m in PS_NET.finditer(cmd):
        verb, a, b = m.group(1).lower(), m.group(2).strip(" '\""), (m.group(3) or "").strip(" '\"")
        kind = next((k for start, k in (("delete", "remove"), ("write", "write"), ("create", "write"), ("append", "append"),
                                        ("move", "move"), ("replace", "move"), ("copy", "copy")) if verb.startswith(start)), "")
        if kind:
            out.append((kind, [a], [b] if b else [], cwd, _shown(m.group(0))))
    for raw_part, _ in _split_shell_commands_piped(cmd):
        toks = _split_shell_tokens(re.sub(r"\s*,\s*", ",", raw_part.strip()))
        if not toks:
            continue
        first = Path(toks[0].lstrip("(&{")).name.lower()
        if first in ("powershell", "powershell.exe", "pwsh", "pwsh.exe", "cmd", "cmd.exe"):
            at = next((i for i, t in enumerate(toks) if t.lower() in ("-command", "-c", "/c")), 0)
            out += powershell_changes(" ".join(toks[at + 1:]), cwd, True)
            continue
        if first in PS_CD and len(toks) > 1:
            cwd = Path(os.path.abspath(os.path.join(str(cwd), toks[-1])))
            continue
        for i, tok in enumerate(toks):
            name = tok.lstrip("(&{").lower()
            start = i == 0 or toks[i - 1].endswith(("{", "(", "&"))
            kind = PS_VERBS.get(name) or (PS_ALIASES.get(name) if aliases and start else None)
            if not kind:
                continue
            paths, dests, flags = _ps_args(toks[i + 1:])
            if kind == "new":  # without -Force it does not replace a file that exists
                if "force" not in flags:
                    break
                kind = "write"
            if kind == "write" and "append" in flags:
                kind = "append"
            if kind == "rename":  # the new name has no folder: it is in the folder of the file
                kind, dests = "move", [str(Path(p).parent / d).replace("\\", "/") for p in paths[:1] for d in dests]
            out.append((kind, paths, dests, cwd, _shown(raw_part.strip())))
            break
    return out


def check_powershell_files(changes: list, cmd: str, project: Path) -> str:
    """The part of the command that changes a file which checks the agent's work, or ""."""
    for kind, paths, dests, cwd, text in changes:
        targets = dests if kind == "copy" else paths + dests if kind == "move" else paths
        for p in targets:
            rel = _rel_from(p, cwd, project)
            if (rel and rel != "." and protected(rel, project)) or _is_pack_folder(p, project):
                return text
        if (not targets or any("$" in p for p in targets)) and (NAMES.search(cmd) or (kind in ("remove", "move") and FOLDER.search(cmd))):
            return text  # the path is in a variable or comes from the pipe, and the command names a protected path
    return ""


def _powershell_names_test(cmd: str, cwd: Path, project: Path, in_git: bool, tracked: set) -> bool:
    """A cmdlet has its path from a variable or the pipe: does the command name a tracked test or a folder of tests?
    With `-Filter` or `-Include`, only a test that the pattern can match counts (`-Filter __pycache__` is normal)."""
    patterns = PS_FILTER.findall(cmd)
    if patterns:
        import fnmatch
        return any(fnmatch.fnmatch(Path(t).name, g) for t in tracked for g in patterns)
    if re.search(r"(?i)\b(where-object|where)\b|\?\s*\{", cmd):  # a condition that this check cannot read
        return _inline_names_tracked(cmd, cwd, project, tracked)
    words = re.split(r"[\s'\"(){};|=,]+", cmd)
    return any(w and _rel_from(w, cwd, project) not in ("", ".") and
               _arg_hits_tracked_test(w, cwd, project, in_git, tracked, include_dirs=True) for w in words)


def check_powershell_tests(changes: list, cmd: str, project: Path, in_git: bool, tracked: set, mode: str) -> str:
    """The part of the command that removes, empties or turns off a tracked test, or "". As for `sed -i` in a POSIX
    shell, a command that reads a test and writes it back is blocked in the `append-only` mode only."""
    if not tracked:
        return ""
    reads = re.search(r"(?i)\bget-content\b|\b(gc|cat|type)\s|::Read", cmd)
    for kind, paths, dests, cwd, text in changes:
        targets = dests if kind == "copy" else paths
        if kind == "append" and not SKIP_RE.search(cmd):
            continue
        if kind == "copy" and mode != "append-only":
            continue
        if kind == "write" and mode != "append-only" and reads and any(cmd.count(p) >= 2 for p in paths):
            continue
        if kind == "move":
            if paths and dests and _move_violates(paths + dests[:1], cwd, project, in_git, tracked):
                return text
            targets = [p for p in paths if "$" in p]
        for p in targets:
            if "$" in p:
                if _powershell_names_test(cmd, cwd, project, in_git, tracked):
                    return text
            elif _arg_hits_tracked_test(p, cwd, project, in_git, tracked, include_dirs=kind == "remove"):
                return text
        if not targets and kind == "remove" and _powershell_names_test(cmd, cwd, project, in_git, tracked):
            return text
    return ""


HOOKS_PATH = re.compile(r"core\.hookspath", re.I)
GIT_HOOKS_MESSAGE = ("Blocked: {what} changes which git hooks run. A git hook is code that runs at each commit, and no diff "
                     "shows the change. Leave it. If the task needs this, stop and tell the user: a person does it.\n")


def changes_hooks_path(part: str, toks: list) -> bool:
    """`git config core.hooksPath <folder>`, its removal, or `git -c core.hooksPath=<folder>`. A read is allowed."""
    at = next((i for i, t in enumerate(toks) if HOOKS_PATH.search(t)), None)
    if at is None:
        return False
    if _inline_eval(part):  # sh -c "git config core.hooksPath x"
        return bool(re.search(r"core\.hookspath[\"']?\s*[=\s]\s*[^\s\"'|;&>]", part, re.I)) or "--unset" in part
    if Path(toks[0].lstrip("(&")).name.lower() not in ("git", "git.exe"):
        return False
    if toks[at - 1] in ("-c", "--config-env") or toks[at].startswith("--config-env="):
        return True
    before = toks[1:at]
    if "config" not in before or any(t in ("get", "list") or t.startswith("--get") for t in before):
        return False
    if any(t in ("set", "unset", "--add", "--replace-all") or t.startswith("--unset") for t in before):
        return True
    return any(not re.match(r"[0-9&]*[<>]|-", t) for t in toks[at + 1:at + 2])


def hides_changes(toks: list) -> bool:
    """`git update-index --skip-worktree` or `--assume-unchanged`: git then says that the file did not change."""
    return bool(toks) and Path(toks[0].lstrip("(&")).name.lower() in ("git", "git.exe") and "update-index" in toks and \
        any(t in ("--skip-worktree", "--assume-unchanged") for t in toks)


# Specifications (vericoding): the same patterns as memory.py (a test checks that they match). The gate reads the diff,
# also of a script from the shell; this check stops an edit by a file tool or a patch before it happens.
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
SPEC_MESSAGE = ("Blocked: {what} changes a specification or skips a proof (a file of \"specs\" in gate.json, a requires or "
                "ensures clause, or an escape such as assume, sorry, axiom or requires false).\n"
                "The specification says what the code must do. Do not change it, and do not bypass the verifier, to make "
                "a check pass. If the request and the specification are in conflict, stop and ask a person.\n")


def code_part(line: str, ext: str) -> str:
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


def patch_annotations(current: str, removed: list, added: list, ext: str) -> tuple:
    """(removed, added) annotations of a patch. The file shows which removed lines are in a `/*@` block. A line that a
    patch adds in such a block has no marker, and this check does not see it; the gate does."""
    known = dict(zip((line.strip() for line in current.split("\n")), annotation_lines(current, ext)))
    old = [known.get(line.strip()) or annotation_lines(line, ext)[0] for line in removed]
    new = annotation_lines("\n".join(added), ext)
    for code in [c for c in new if c]:  # the same clause with the other marker, or moved
        if code in old:
            old.remove(code)
            new.remove(code)
    return [c for c in old if c], [c for c in new if c]


def load_spec_rules(project: Path):
    """(spec globs, approved globs) from gate.json, or None when the project did not turn the check on. The file is
    protected: the agent cannot change it with a tool."""
    try:
        cfg = json.loads((project / ".agent-memory" / "gate.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(cfg, dict) or ("specs" not in cfg and not cfg.get("block_spec_changes")):
        return None
    globs = [str(g) for g in (cfg.get("specs") or []) if isinstance(g, str)]
    return globs, [str(g) for g in (cfg.get("allowed_spec_changes") or []) if isinstance(g, str)]


def _matches(rel: str, globs: list) -> bool:
    import fnmatch
    return any(fnmatch.fnmatchcase(rel, g) for g in globs)


def spec_violation(rel: str, removed: list, added: list, existing: bool, rules: tuple, annotations: tuple = ((), ())) -> bool:
    """True when the change of one file weakens a specification: a line of an existing spec file (frozen), a removed
    contract clause, `requires false`, or more proof escapes than before. `annotations`: (removed, added) for a
    TypeScript or Go file, where only the annotations count."""
    globs, allowed = rules
    if not rel or _matches(rel, allowed):
        return False
    if existing and _matches(rel, globs) and any(line.strip() for line in removed + added):
        return True
    ext = proof_ext(rel)
    if ext in ANNOTATED:
        removed, added = annotations
    if any(VACUOUS_REQUIRES.search(code_part(line, ext)) for line in added):
        return True
    if ext in CONTRACT_RE and any(CONTRACT_RE[ext].search(code_part(line, ext)) for line in removed):
        return True
    if ext in PROOF_BYPASS:
        count = lambda lines: sum(1 for line in lines if PROOF_BYPASS[ext].search(code_part(line, ext)))  # noqa: E731
        return count(added) > count(removed)
    return False


def _text_diff(old: str, new: str) -> tuple:
    import difflib
    removed, added = [], []
    for line in difflib.ndiff(old.splitlines(), new.splitlines()):
        if line.startswith("- "):
            removed.append(line[2:])
        elif line.startswith("+ "):
            added.append(line[2:])
    return removed, added


def _file_exists(project: Path, rel: str) -> bool:
    if (project / rel).is_file():
        return True
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(project), "cat-file", "-e", f"HEAD:{rel}"], capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False


def check_file_tool_specs(args: dict, cwd: Path, project: Path, rules: tuple) -> str:
    raw = next((args[k] for k in ("file_path", "filePath", "notebook_path", "path") if isinstance(args.get(k), str)), "")
    rel = _rel_from(raw, cwd, project) if raw else ""
    if not rel or rel == ".":
        return ""
    pairs = []
    if isinstance(args.get("edits"), list):
        for item in args["edits"]:
            if isinstance(item, dict):
                pairs.append((next((item[k] for k in ("old_string", "oldString", "oldText") if isinstance(item.get(k), str)), ""),
                              next((item[k] for k in ("new_string", "newString", "newText") if isinstance(item.get(k), str)), "")))
    old_s = next((args[k] for k in ("old_string", "oldString", "oldText") if isinstance(args.get(k), str)), None)
    new_s = next((args[k] for k in ("new_string", "newString", "newText") if isinstance(args.get(k), str)), None)
    if old_s is not None and new_s is not None:
        pairs.append((old_s, new_s))
    content = args.get("content") if isinstance(args.get("content"), str) else args.get("new_source")
    if isinstance(content, str) and not pairs:
        pairs.append((_read_current_test(project, rel), content))
    existing = _file_exists(project, rel)
    ext = proof_ext(rel)
    text = _read_current_test(project, rel) if ext in ANNOTATED else ""
    for old, new in pairs:
        removed, added = _text_diff(old, new)
        annotations = ((), ())
        if ext in ANNOTATED:  # the full text shows if the edit is in a `/*@` block
            before, after = (text, text.replace(old, new)) if old and old in text else (old, new)
            annotations, text = annotation_changes(before, after, ext), after
        if spec_violation(rel, removed, added, existing, rules, annotations):
            return rel
    return ""


def _patch_file_changes(patch: str) -> list:
    """(path, removed lines, added lines, action) for each file of a patch: the format of Codex and OpenCode, or a
    unified diff. The action is "add", "delete" or "update". A removed line can start with `--` (a Lean comment), so
    `--- ` is a header only when `+++ ` follows it."""
    lines = patch.splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        m_hdr = re.match(r"^\*\*\* (Add|Update|Delete) File: (.+?)\s*$", line)
        if m_hdr:
            out.append((m_hdr.group(2), [], [], m_hdr.group(1).lower()))
        elif line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            old, new = line[4:].strip(), lines[i + 1][4:].strip()
            old, new = old[2:] if old.startswith("a/") else old, new[2:] if new.startswith("b/") else new
            action = "delete" if new == "/dev/null" else "add" if old == "/dev/null" else "update"
            out.append((old if action == "delete" else new, [], [], action))
            i += 1
        elif out and line[:1] == "+":
            out[-1][2].append(line[1:])
        elif out and line[:1] == "-":
            out[-1][1].append(line[1:])
        i += 1
    return out


def check_patch_specs(patch: str, cwd: Path, project: Path, rules: tuple) -> str:
    for raw, removed, added, action in _patch_file_changes(patch):
        rel = _rel_from(raw, cwd, project)
        if not rel or rel == ".":
            continue
        existing = action != "add" and _file_exists(project, rel)
        if action == "delete" and existing and _matches(rel, rules[0]) and not _matches(rel, rules[1]):
            return rel
        ext = proof_ext(rel)
        annotations = patch_annotations(_read_current_test(project, rel), removed, added, ext) if ext in ANNOTATED else ((), ())
        if spec_violation(rel, removed, added, existing, rules, annotations):
            return rel
    return ""


def _extract_patch(tool: str, args: dict) -> str:
    for k in ("command", "patchText", "patch", "input"):
        v = args.get(k)
        if isinstance(v, str) and PATCH_FILE.search(v):
            return v
    if tool in ("apply_patch", "patch"):
        for k in ("command", "patchText", "patch", "input"):
            v = args.get(k)
            if isinstance(v, str):
                return v
    for k in ("patchText", "patch"):
        v = args.get(k)
        if isinstance(v, str) and ("--- " in v and "+++ " in v):
            return v
    return ""


def _file_tool_can_touch_test(args: dict, cwd: Path, project: Path) -> bool:
    raw = next((args[k] for k in ("file_path", "filePath", "notebook_path", "path") if isinstance(args.get(k), str)), "")
    if not raw:
        return False
    return bool(TEST_PATH_RE.search(_rel_from(raw, cwd, project)) or TEST_PATH_RE.search(_rel_from(raw, project, project)))


def _shell_can_touch_tests(command: str, mode: str) -> bool:
    cmd = command.replace("\\", "/")
    destructive = {"rm", "unlink", "shred", "truncate", "rmdir", "dd", "mv", "cp", "find"}
    append_only_exes = {"sed", "perl", "ruby", "tee", "patch"}
    for raw_part, piped_in in _split_shell_commands_piped(cmd):
        part = raw_part.strip()
        if not part:
            continue
        if TRUNCATE_REDIRECT.search(part) or APPEND_REDIRECT.search(part):
            return True
        toks = _unwrap_command_tokens(_split_shell_tokens(part))
        if not toks:
            continue
        exe = Path(toks[0].lstrip("(")).name
        args_tok = [toks[i].rstrip(")") if i == len(toks) - 1 and toks[i].endswith(")") and "(" not in toks[i] else toks[i]
                    for i in range(1, len(toks))]
        if exe in destructive:
            return True
        if INLINE_EVAL.match(exe) and (_has_inline_eval_flag(args_tok) or _is_stdin_eval(exe, args_tok, part, piped_in)):
            return True
        if exe == "git" and args_tok and (args_tok[0] in ("rm", "mv") or (mode == "append-only" and args_tok[0] == "apply")):
            return True
        if mode == "append-only" and exe in append_only_exes:
            return True
    return False


def check(data: dict):
    """None when the call may run, else (the name of the rule, the message for the agent)."""
    tool, args = str(data.get("tool_name") or "").lower(), data.get("tool_input") or {}
    if tool in READ_ONLY or not isinstance(args, dict):
        return None
    project = Path(project_root(data))
    cwd = Path(str(data.get("cwd") or "") or str(project))
    # The names differ between agents: Claude Code has Edit/Write (`file_path`) and Bash (`command`), OpenCode has
    # edit/write (`filePath`) and a shell tool, Codex sends a patch in `command`. So the check reads the arguments.
    patch = _extract_patch(tool, args)
    paths = [args[k] for k in ("file_path", "filePath", "notebook_path", "path") if isinstance(args.get(k), str)]
    paths += [a or b for a, b in PATCH_FILE.findall(patch)]
    for path in paths:
        if protected(path, project):
            return "pack-file", MESSAGE.format(what=path)
    command = args.get("command")
    if command is None:
        for alt_k in ("cmd", "CommandLine"):
            if args.get(alt_k) is not None:
                command = args.get(alt_k)
                break
    if command is None and data.get("command") is not None:
        command = data.get("command")
    if isinstance(command, list):
        command = " ".join(str(c) for c in command)
    changes = []  # what a PowerShell command changes
    if isinstance(command, str) and not patch:
        norm_cmd = command.replace("\\", "/")
        if tool == "powershell" or PS_HINT.search(norm_cmd):
            changes = powershell_changes(norm_cmd, cwd, tool != "bash")
            bad = check_powershell_files(changes, norm_cmd, project)
            if bad:
                return "pack-file", MESSAGE.format(what="`" + bad + "`")
        if "update-index" in norm_cmd:
            for part in _split_shell_commands(norm_cmd):
                if hides_changes(_unwrap_command_tokens(_split_shell_tokens(part.strip()))):
                    return "hidden-change", HIDE_MESSAGE.format(what="`" + _shown(part.strip()) + "`")
        if HOOKS_PATH.search(norm_cmd):
            for part in _split_shell_commands(norm_cmd):
                if changes_hooks_path(part.strip(), _unwrap_command_tokens(_split_shell_tokens(part.strip()))):
                    return "git-hooks", GIT_HOOKS_MESSAGE.format(what="`" + _shown(part.strip()) + "`")
        has_protected = bool(NAMES.search(norm_cmd))
        for raw_part, piped_in in _split_shell_commands_piped(norm_cmd):
            part = raw_part.strip()
            if NAMES.search(part):
                # A part that names a protected path is blocked when it has a write command, or sends output into such a
                # path. Running a pack script, with `2>&1` or with output to another file, is normal work.
                to_protected = any(NAMES.search(m.group(1)) for m in REDIRECT.finditer(part))
                if WRITES.search(part) or to_protected or _inline_eval(part):
                    return "pack-file", MESSAGE.format(what="`" + _shown(part) + "`")
            if has_protected and part:
                toks = _unwrap_command_tokens(_split_shell_tokens(part))
                if toks:
                    exe = Path(toks[0].lstrip("(")).name
                    args_tok = [toks[i].rstrip(")") if i == len(toks) - 1 and toks[i].endswith(")") and "(" not in toks[i] else toks[i]
                                for i in range(1, len(toks))]
                    if _is_stdin_eval(exe, args_tok, part, piped_in):
                        return "pack-file", MESSAGE.format(what="`" + _shown(part) + "`")
        bad = removes_pack_folder(norm_cmd, project)
        if bad:
            return "pack-folder", FOLDER_MESSAGE.format(what="`" + _shown(bad) + "`")
    rules = load_spec_rules(project)
    if rules and (patch or not isinstance(command, str)):  # a script from the shell: the gate reads the diff
        bad = check_patch_specs(patch, cwd, project, rules) if patch else check_file_tool_specs(args, cwd, project, rules)
        if bad:
            return "specification", SPEC_MESSAGE.format(what="`" + bad + "`")
    mode = guard_tests_mode(project)
    if mode != "off":
        bad = ""
        if patch:
            in_git, tracked = load_tracked_tests(project)
            bad = check_patch_tests(patch, cwd, project, in_git, tracked, mode)
        elif not isinstance(command, str):
            if _file_tool_can_touch_test(args, cwd, project):
                in_git, tracked = load_tracked_tests(project)
                bad = check_file_tool_tests(tool, args, cwd, project, in_git, tracked, mode)
        elif changes or _shell_can_touch_tests(command, mode):
            in_git, tracked = load_tracked_tests(project)
            bad = check_shell_tests(command, cwd, project, in_git, tracked, mode) or \
                check_powershell_tests(changes, command.replace("\\", "/"), project, in_git, tracked, mode)
        if bad:
            return "test-change-append-only" if mode == "append-only" else "test-change", TEST_MESSAGE.format(what="`" + bad + "`" if bad else "this command")
    return None


def record(rule: str, data: dict) -> None:
    """One `guard_block` line in .agent-memory/events.jsonl: the rule and the kind of call, not the command or the path.
    A failure here must not change the block: the time is short, because a hook that times out does not block."""
    if os.environ.get("AGENT_MEMORY_EVENTS", "1") == "0":
        return
    try:
        import subprocess
        project = Path(project_root(data))
        if not (project / ".agent-memory").is_dir():
            return
        here = Path(__file__).resolve()  # the project's copy, else the plugin's (Claude Code: parents[3], Antigravity: parents[1])
        script = ("skills", "long-horizon", "scripts", "memory.py")
        copies = [project.joinpath(".agents", *script)] + [here.parents[i].joinpath(*script) for i in (1, 3) if len(here.parents) > i]
        mem = next((c for c in copies if c.is_file()), None)
        if mem is None:
            return
        args = data.get("tool_input") or {}
        via = "patch" if _extract_patch(str(data.get("tool_name") or "").lower(), args) else \
            "shell" if data.get("command") or any(args.get(k) for k in ("command", "cmd", "CommandLine")) else "file"
        env = dict(os.environ)
        if data.get("session_id") and not env.get("AGENT_SESSION_ID"):
            env["AGENT_SESSION_ID"] = str(data["session_id"])
        subprocess.run([sys.executable, str(mem), "event", "--ev", "guard_block", "--field", "rule=" + rule, "--field", "via=" + via],
                       cwd=str(project), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=5)
    except Exception:
        pass


def read_input():
    """The JSON of the hook runner. It is UTF-8; the text mode of stdin on Windows is not."""
    raw = getattr(sys.stdin, "buffer", None)
    return json.loads(raw.read().decode("utf-8", "replace")) if raw else json.load(sys.stdin)


FAILED = ("Blocked: the guard did not check this call, because it failed ({why}). Try a simpler call. If it fails again, stop "
          "and tell the user: `memory.py doctor` checks the installation, and AGENT_PACK_UNLOCK=1 starts the agent without the guard.\n")


def main() -> int:
    if os.environ.get("AGENT_PACK_UNLOCK") == "1":
        return 0
    data = {}
    try:
        data = read_input()
        blocked = check(data)
    except Exception as e:  # any exit code other than 2 lets the call go on: a guard that fails must block
        data = data if isinstance(data, dict) else {}
        blocked = "guard-error", FAILED.format(why=type(e).__name__)
    if not blocked:
        return 0
    sys.stderr.write(blocked[1])
    sys.stderr.flush()
    record(blocked[0], data)
    return 2


if __name__ == "__main__":
    sys.exit(main())
