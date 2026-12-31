#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Carlos André Ferreira. Part of the AI Quality Pack (https://github.com/CarlosAndreFerreira/ai-quality-pack), MIT License: keep this notice in copies.
"""Claude Code PostToolUse hook: format the edited file with the project's formatter, if installed.

A file that did not follow the formatter in the last commit stays as it is.

Never blocks the agent: always exits 0. Stdlib only, cross-platform.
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
import sys
from pathlib import Path

FORMATTABLE_EXTS = {".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json", ".css", ".md", ".go", ".rs"}


def run(cmd) -> bool:
    import subprocess
    try:
        return subprocess.run(cmd, capture_output=True, timeout=60).returncode in (0, 1)
    except Exception:
        return False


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


def edited_files(args: dict, base: str) -> list:
    """The files that an edit tool changed: `file_path` (Claude Code), `filePath` (OpenCode), or a patch (Codex)."""
    paths = [args[k] for k in ("file_path", "filePath", "path") if isinstance(args.get(k), str)]
    for k in ("command", "patchText", "patch", "input"):
        if isinstance(args.get(k), str) and "*** " in args[k]:
            import re
            patch_re = re.compile(r"^\*\*\* (?:Add|Update) File: (.+?)\s*$|^\*\*\* Move to: (.+?)\s*$", re.M)
            paths += [a or b for a, b in patch_re.findall(args[k])]
    out = []
    for p in paths:
        full = p if os.path.isabs(p) else os.path.join(base, p)
        if os.path.isfile(full) and full not in out:
            out.append(full)
    return out


def main():
    try:
        data = json.load(sys.stdin)
        args = data.get("tool_input") or {}
        assert isinstance(args, dict)
    except Exception:
        return
    base = str(data.get("cwd") or "") or os.getcwd()  # a relative path is relative to the folder of the session
    files = [p for p in edited_files(args, base) if os.path.splitext(p)[1].lower() in FORMATTABLE_EXTS]
    if not files:
        return
    project = project_root(data)
    if project and Path(project).is_dir():
        os.chdir(project)
    for path in files:
        format_file(path)


def rust_edition(path: str) -> list:
    """`rustfmt` alone uses the 2015 edition and stops at an `async fn`. The edition is in the nearest Cargo.toml, or in
    the one of the workspace above it."""
    import re
    for folder in Path(path).resolve().parents:
        try:
            m = re.search(r'^\s*edition\s*=\s*"(20\d\d)"', (folder / "Cargo.toml").read_text(encoding="utf-8", errors="replace"), re.M)
        except OSError:
            continue
        if m:
            return ["--edition", m.group(1)]
    return []


def formatter(path: str) -> "tuple":
    """The formatter of the project for this file, as a command that reads the text on stdin and prints the result, and
    the folder where it runs. No command: the project has no formatter for this file."""
    import shutil
    ext, here = Path(path).suffix.lower(), os.path.dirname(path)
    if ext in (".py", ".pyi"):
        # Prefer the project's pinned ruff without syncing the environment on every edit
        # (`uv run` would otherwise create .venv / rewrite uv.lock); fall back to ruff on PATH.
        uv = ["uv", "run", "--no-sync", "--quiet", "ruff"]
        if shutil.which("uv") and output(uv + ["--version"], b"", None) is not None:
            return uv + ["format", "--stdin-filename", path, "-"], None
        if shutil.which("ruff"):
            return ["ruff", "format", "--stdin-filename", path, "-"], None
    elif ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json", ".css", ".md"):
        for script in ("bin/prettier.cjs", "bin-prettier.js"):  # not `npx`: on Windows it is a .cmd file, and did not start
            if Path("node_modules/prettier", script).exists() and shutil.which("node"):
                return ["node", "node_modules/prettier/" + script, "--log-level", "warn", "--stdin-filepath", path], None
    elif ext == ".go" and shutil.which("gofmt"):
        return ["gofmt"], here
    elif ext == ".rs" and shutil.which("rustfmt"):  # with a file name it also formats the child modules of the file
        return ["rustfmt", "--emit", "stdout", *rust_edition(path)], here
    return [], None


def output(cmd: list, text: bytes, cwd) -> "bytes | None":
    import subprocess
    try:
        r = subprocess.run(cmd, input=text, capture_output=True, timeout=30, cwd=cwd or None)
        return r.stdout.replace(b"\r\n", b"\n") if r.returncode == 0 else None
    except Exception:
        return None


def followed_the_format(path: str, cmd: list, cwd) -> bool:
    """Was the file of the last commit formatted already? If not, the project does not use this formatter for it, and the
    result would be a large change that nobody asked for. A new file, or a folder without git, has no such text."""
    import subprocess
    try:
        r = subprocess.run(["git", "show", "HEAD:./" + os.path.basename(path)], cwd=os.path.dirname(path), capture_output=True, timeout=10)
    except Exception:
        return True
    old = r.stdout.replace(b"\r\n", b"\n")
    return r.returncode != 0 or output(cmd, old, cwd) == old


def format_file(path: str) -> None:
    cmd, cwd = formatter(path)
    if not cmd or not followed_the_format(path, cmd, cwd):
        return
    text = Path(path).read_bytes()
    plain = text.replace(b"\r\n", b"\n")
    new = output(cmd, plain, cwd)
    if new and new != plain:
        Path(path).write_bytes(new.replace(b"\n", b"\r\n") if b"\r\n" in text else new)
    if "ruff" in cmd:
        run(cmd[:cmd.index("ruff") + 1] + ["check", "--fix", "--quiet", path])


if __name__ == "__main__":
    main()
    sys.exit(0)
