#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Carlos André Ferreira. Part of the AI Quality Pack (https://github.com/CarlosAndreFerreira/ai-quality-pack), MIT License: keep this notice in copies.
"""Antigravity native hook adapter for the AI Quality Pack.

Translates Antigravity camelCase lifecycle payloads (SessionStart, PreToolUse,
PostToolUse, Stop) into the pack's existing scripts without duplicating logic.
Silent outside projects with `.agent-memory/`. Never blocks on its own errors.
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
import time
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
TERMINAL_REASONS = {
    "USER_CANCELED",
    "ERROR",
    "MAX_INVOCATIONS",
    "MAX_FORCED_INVOCATIONS",
    "MAX_TOKEN_BUDGET_EXCEEDED",
    "TERMINAL_STEP_TYPE",
    "TERMINAL_CUSTOM_HOOK",
    "INJECTED_RESPONSE",
}
STOP_STATE_TTL = 3600
STOP_STATE_PRUNE = 86400
STOP_STATE_MAX_ENTRIES = 100


def emit(payload: dict) -> int:
    sys.stdout.write(json.dumps(payload) + "\n")
    return 0


def first_str(args: dict, keys: tuple) -> str:
    for k in keys:
        v = args.get(k)
        if isinstance(v, str) and v:
            return v
    return ""


def first_str_or_none(args: dict, keys: tuple):
    for k in keys:
        v = args.get(k)
        if isinstance(v, str):
            return v
    return None


def candidate_dirs(data: dict) -> list:
    dirs = []
    cwd = data.get("cwd")
    if isinstance(cwd, str) and cwd and Path(cwd).is_dir():
        dirs.append(cwd)
    ws = data.get("workspacePaths")
    if isinstance(ws, list):
        for p in ws:
            if isinstance(p, str) and p and Path(p).is_dir() and p not in dirs:
                dirs.append(p)
    if not dirs:
        dirs.append(os.getcwd())
    return dirs


def _git_top(folder: str) -> str:
    if os.environ.get("GIT_DIR"):
        import subprocess
        try:
            return subprocess.run(
                ["git", "-C", folder, "rev-parse", "--show-toplevel"],
                capture_output=True, text=True, timeout=10,
            ).stdout.strip()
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
    base_dirs = candidate_dirs(data)
    candidates = list(base_dirs)
    for d in base_dirs:
        top = _git_top(d)
        if top and Path(top).is_dir() and top not in candidates:
            candidates.append(top)
    for d in candidates:
        if (Path(d) / ".agent-memory").is_dir():
            return d
    return candidates[0]


def resolve_scripts(project: Path) -> dict:
    proj_mem = project / ".agents" / "skills" / "long-horizon" / "scripts" / "memory.py"
    plug_mem = PLUGIN_ROOT / "skills" / "long-horizon" / "scripts" / "memory.py"
    mem = proj_mem if proj_mem.is_file() else plug_mem

    scripts = {"memory": mem}
    for name in ("guard_pack_files.py", "format_on_edit.py", "gate_on_stop.py"):
        proj_hook = project / ".claude" / "hooks" / name
        plug_hook = PLUGIN_ROOT / "hooks" / name
        scripts[name] = proj_hook if proj_hook.is_file() else plug_hook
    return scripts


def run_script(script: Path, args: list, payload: dict, env: dict, cwd: str, timeout: int):
    import subprocess
    if not script.is_file():
        return None
    try:
        return subprocess.run(
            [sys.executable, str(script)] + args,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            cwd=cwd,
            env=env,
            timeout=timeout,
        )
    except Exception:
        return None


def guard_enabled(project: Path) -> bool:
    cfg_path = project / ".agent-memory" / "config.json"
    if not cfg_path.is_file():
        return True
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(cfg, dict) and cfg.get("guard") is False:
            return False
    except Exception:
        pass
    return True


def map_tool_call(tool_call: dict) -> tuple:
    raw_name = str(tool_call.get("name") or "")
    name = raw_name.lower()
    raw_args = tool_call.get("args")
    args = raw_args if isinstance(raw_args, dict) else {}

    if name == "run_command":
        cmd = args.get("CommandLine") or args.get("command") or ""
        return "Bash", {"command": cmd}

    path = first_str(args, ("Path", "TargetFile", "AbsolutePath", "file_path", "filePath", "path"))
    if name in ("write_file", "write_to_file"):
        content = first_str_or_none(args, ("Content", "CodeContent", "content"))
        mapped = {"file_path": path}
        if content is not None:
            mapped["content"] = content
        return "Write", mapped

    if name in ("edit_file", "replace_file_content", "multi_replace_file_content"):
        mapped = {"file_path": path}
        chunks = args.get("ReplacementChunks")
        if isinstance(chunks, list):
            edits = []
            for item in chunks:
                if isinstance(item, dict):
                    edits.append({
                        "old_string": item.get("TargetContent", ""),
                        "new_string": item.get("ReplacementContent", ""),
                    })
            mapped["edits"] = edits
        else:
            old_s = first_str_or_none(args, ("Target", "TargetContent", "old_string"))
            new_s = first_str_or_none(args, ("Replacement", "ReplacementContent", "new_string"))
            if old_s is not None and new_s is not None:
                mapped["old_string"] = old_s
                mapped["new_string"] = new_s
        return "Edit", mapped

    return raw_name, args


def host_stop_active(data: dict) -> bool:
    """True when the Antigravity payload says this Stop follows an earlier continuation in the same turn.
    `executionNum` is not used: the documentation calls it only "the sequence number of the execution attempt", and
    its example has `executionNum: 1` on a plain stop. A rule `executionNum > 0` could release the gate at the first
    stop of each turn. The block marker of the turn (`is_local_stop_active`) stops the loop."""
    for key in ("continuationActive", "continuation_active", "stopHookActive", "stop_hook_active"):
        if data.get(key):
            return True
    return False


def stop_state_path() -> Path:
    """Store Antigravity per-turn stop state outside the project repo so git status stays clean."""
    plugin_data = os.environ.get("PLUGIN_DATA")
    if plugin_data:
        return Path(plugin_data) / "agy-stop-state.json"
    if hasattr(os, "getuid"):
        user_tag = str(os.getuid())
    else:
        import re
        raw_user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
        user_tag = re.sub(r"[^A-Za-z0-9._-]", "_", raw_user) or "user"
    import tempfile
    return Path(tempfile.gettempdir()) / f"aqp-agy-stop-{user_tag}.json"


def _is_user_transcript_entry(entry: dict) -> bool:
    return entry.get("type") in ("USER_INPUT", "USER_MESSAGE") or str(entry.get("source") or "").startswith("USER")


def turn_signature(data: dict) -> str:
    """Identify the current user turn using the latest transcript user step, or fall back to lastUserInput."""
    import hashlib
    tp = data.get("transcriptPath")
    if isinstance(tp, str) and tp:
        path = Path(tp)
        if path.is_file():
            try:
                with path.open("rb") as fh:
                    fh.seek(0, os.SEEK_END)
                    size = fh.tell()
                    fh.seek(max(0, size - 262144), os.SEEK_SET)
                    tail = fh.read().decode("utf-8", errors="replace")
                for line in reversed(tail.splitlines()):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(entry, dict) and _is_user_transcript_entry(entry):
                        if entry.get("step_index") is not None:
                            return f"step:{entry.get('step_index')}:{entry.get('created_at')}"
                        digest = hashlib.sha256(line.encode("utf-8", "replace")).hexdigest()[:16]
                        return f"line:{digest}"
            except Exception:
                pass
    last_input = str(data.get("lastUserInput") or "")
    digest = hashlib.sha256(last_input.encode("utf-8", "replace")).hexdigest()[:16]
    return f"input:{digest}"


def stop_state_key(project: str, conv_id: str) -> str:
    return f"{os.path.realpath(project)}::{conv_id}"


def _load_stop_state() -> dict:
    try:
        raw = json.loads(stop_state_path().read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_stop_state(state: dict) -> None:
    import tempfile
    try:
        path = stop_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".agy-stop-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
            os.replace(tmp_name, str(path))
        except Exception:
            try:
                os.unlink(tmp_name)
            except Exception:
                pass
            path.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


def is_local_stop_active(project: str, conv_id: str, turn_sig: str) -> bool:
    entry = _load_stop_state().get(stop_state_key(project, conv_id))
    if not isinstance(entry, dict) or entry.get("turn") != turn_sig:
        return False
    ts = entry.get("ts")
    return isinstance(ts, (int, float)) and (time.time() - float(ts)) < STOP_STATE_TTL


def mark_stop_blocked(project: str, conv_id: str, turn_sig: str) -> None:
    now = time.time()
    state = {
        k: v for k, v in _load_stop_state().items()
        if isinstance(v, dict) and isinstance(v.get("ts"), (int, float)) and (now - float(v["ts"])) < STOP_STATE_PRUNE
    }
    state[stop_state_key(project, conv_id)] = {"turn": turn_sig, "ts": now}
    if len(state) > STOP_STATE_MAX_ENTRIES:
        newest = sorted(state.items(), key=lambda kv: float(kv[1].get("ts", 0)), reverse=True)[:STOP_STATE_MAX_ENTRIES]
        state = dict(newest)
    _save_stop_state(state)


def clear_stop_state(project: str, conv_id: str) -> None:
    state = _load_stop_state()
    key = stop_state_key(project, conv_id)
    if key in state:
        state.pop(key, None)
        _save_stop_state(state)


def handle_start(data: dict, project: str, scripts: dict, env: dict) -> int:
    clear_stop_state(project, str(data.get("conversationId") or ""))
    payload = {
        "session_id": data.get("conversationId") or "",
        "cwd": project,
        "source": "startup",
    }
    r = run_script(scripts["memory"], ["start"], payload, env, project, timeout=25)
    if r is not None and r.returncode == 0 and r.stdout.strip():
        return emit({"injectSteps": [{"systemMessage": {"systemMessage": r.stdout.strip()}}]})
    return emit({})


GUARD_FAILED = ("Blocked: the guard of the AI Quality Pack did not run, so it did not check this call. Try again one time. "
                "If it fails again, stop and tell the user: `memory.py doctor` shows the cause, and `\"guard\": false` in "
                ".agent-memory/config.json turns the guard off.")


def handle_guard(data: dict, project: str, cwd: str, scripts: dict, env: dict) -> int:
    if not guard_enabled(Path(project)):
        return emit({"decision": "allow"})
    tool_call = data.get("toolCall")
    if not isinstance(tool_call, dict):
        return emit({"decision": "allow"})
    tool_name, tool_input = map_tool_call(tool_call)
    payload = {"tool_name": tool_name, "tool_input": tool_input, "cwd": cwd}
    r = run_script(scripts["guard_pack_files.py"], [], payload, env, project, timeout=10)  # below the 15 s of hooks.json
    if r is not None and r.returncode == 2:
        reason = (r.stderr or r.stdout).strip() or "Blocked by AI Quality Pack guard."
        return emit({"decision": "deny", "reason": reason})
    if r is None or r.returncode != 0:  # it crashed, was too slow or is missing: it did not check this call
        return emit({"decision": "deny", "reason": GUARD_FAILED})
    return emit({"decision": "allow"})


def handle_format(data: dict, project: str, cwd: str, scripts: dict, env: dict) -> int:
    if data.get("error"):
        return emit({})
    tool_call = data.get("toolCall")
    if not isinstance(tool_call, dict):
        return emit({})
    raw_args = tool_call.get("args")
    args = raw_args if isinstance(raw_args, dict) else {}
    path = first_str(args, ("Path", "TargetFile", "AbsolutePath", "file_path", "filePath", "path"))
    if not path:
        return emit({})
    payload = {"tool_name": "Edit", "tool_input": {"file_path": path}, "cwd": cwd}
    run_script(scripts["format_on_edit.py"], [], payload, env, project, timeout=55)
    return emit({})


def stop_budget(project: Path) -> int:
    try:
        cfg = json.loads((project / ".agent-memory" / "gate.json").read_text(encoding="utf-8"))
        return min(int(cfg.get("timeout", 900)) * max(1, len(cfg.get("commands", []))) + 60, 21000)
    except Exception:
        return 1800


def handle_stop(data: dict, project: str, cwd: str, scripts: dict, env: dict) -> int:
    conv_id = str(data.get("conversationId") or "")
    if str(data.get("terminationReason") or "") in TERMINAL_REASONS:
        clear_stop_state(project, conv_id)
        return emit({})
    turn_sig = turn_signature(data)
    stop_active = host_stop_active(data) or is_local_stop_active(project, conv_id, turn_sig)
    payload = {
        "session_id": conv_id,
        "stop_hook_active": stop_active,
        "cwd": cwd,
    }
    r = run_script(scripts["gate_on_stop.py"], [], payload, env, project, timeout=stop_budget(Path(project)) + 300)  # above the limit of the hook itself: its own timeout must block
    if r is not None and r.returncode == 2:
        reason = (r.stderr or r.stdout).strip()
        if reason:
            mark_stop_blocked(project, conv_id, turn_sig)
            return emit({"decision": "continue", "reason": reason})
    clear_stop_state(project, conv_id)
    return emit({})


def main() -> int:
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    if event not in ("start", "guard", "format", "stop"):
        sys.stderr.write("aqp_agy_hook.py: usage: aqp_agy_hook.py start|guard|format|stop\n")
        return 1
    uses_pack = False
    try:
        try:
            raw = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        except ValueError:
            raw = None
            if event != "guard":
                return emit({})
        data = raw if isinstance(raw, dict) else {}
        project = project_root(data)
        uses_pack = (Path(project) / ".agent-memory").is_dir()
        if not uses_pack:
            return emit({"decision": "allow"} if event == "guard" else {})
        if event == "guard" and not data:
            return emit({"decision": "deny", "reason": GUARD_FAILED})
        cwd = first_str(data, ("cwd",)) or project
        scripts = resolve_scripts(Path(project))
        env = dict(os.environ)
        env["AGENT_PROJECT_DIR"] = project
        env["AGENT_MEMORY_SCRIPT"] = str(scripts["memory"])
        if event == "start":
            return handle_start(data, project, scripts, env)
        if event == "guard":
            return handle_guard(data, project, cwd, scripts, env)
        if event == "format":
            return handle_format(data, project, cwd, scripts, env)
        return handle_stop(data, project, cwd, scripts, env)
    except Exception:
        if event == "guard":
            return emit({"decision": "deny", "reason": GUARD_FAILED} if uses_pack else {"decision": "allow"})
        return emit({})


if __name__ == "__main__":
    sys.exit(main())
