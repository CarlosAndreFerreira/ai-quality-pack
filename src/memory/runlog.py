"""The run log (events.jsonl): identity, the chain of events, hook input, and text that is safe to record."""
import contextlib
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Iterator, List

from .base import (
    CHAIN_START, EVENTS, EVENTS_LOCK, EVENTS_MAX, EVENTS_OLD, PACK_VERSION, ROOT, SECRET_RE, SESSION, append_line,
    git)


# ---------------------------------------------------------------- run log (observability)
def session_id() -> str:
    """The agent session that this command belongs to: AGENT_SESSION_ID, or the id the SessionStart hook saved."""
    sid = os.environ.get("AGENT_SESSION_ID", "")
    if not sid:
        with contextlib.suppress(OSError, IndexError):
            sid = SESSION.read_text(encoding="utf-8").splitlines()[0].strip()
    return CTRL_RE.sub("", sid)[:80]


_IDENTITY: Dict[str, str] = {}
_POLICY = ""  # hash of the gate configuration that this run used; set_policy sets it


def set_policy(cfg: dict) -> None:
    """Which version of the rules gave the result: it goes in each gate line of the run log."""
    import hashlib
    global _POLICY
    _POLICY = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def identity() -> Dict[str, str]:
    """Who this run log line belongs to. `actor`: AGENT_ACTOR, else GITHUB_ACTOR, else the git user e-mail.
    `model`: AGENT_MODEL, else the model that the SessionStart hook reported. `pack`: the version of this script."""
    if not _IDENTITY:
        model = os.environ.get("AGENT_MODEL", "")
        if not model:
            with contextlib.suppress(OSError, IndexError):
                model = SESSION.read_text(encoding="utf-8").splitlines()[1].strip()
        _IDENTITY.update(actor=os.environ.get("AGENT_ACTOR") or os.environ.get("GITHUB_ACTOR") or git("config", "user.email"),
                         model=model, pack=PACK_VERSION)
        for k in _IDENTITY:
            _IDENTITY[k] = CTRL_RE.sub("", _IDENTITY[k])[:80]
    return _IDENTITY


def event_hash(rec: dict) -> str:
    """Hash of one run log line. `prev` is part of the line, so each hash covers all the lines before it."""
    import hashlib
    body = json.dumps({k: v for k, v in rec.items() if k != "h"}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]


def last_event_hash() -> str:
    """`h` of the last line of the run log (the rotated file, if the current file is new)."""
    for path in (EVENTS, EVENTS_OLD):
        try:
            with path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 16384))
                lines = [l for l in fh.read().decode("utf-8", "replace").splitlines() if l.strip()]
            if lines:
                return str(json.loads(lines[-1]).get("h") or CHAIN_START)
        except (OSError, ValueError, AttributeError):
            continue
    return CHAIN_START


@contextlib.contextmanager
def events_lock(timeout: float = 10.0) -> Iterator[bool]:
    """A lock of its own for the run log: log_event runs inside commands that hold the memory lock.
    Yields False when it cannot get the lock; the caller then writes the line without a hash."""
    deadline, got = time.time() + timeout, False
    while not got:
        try:
            os.close(os.open(str(EVENTS_LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            got = True
        except FileExistsError:
            try:
                if time.time() - EVENTS_LOCK.stat().st_mtime > 30:  # left by a process that crashed
                    EVENTS_LOCK.unlink()
                    continue
            except OSError:
                continue
            if time.time() > deadline:
                break
            time.sleep(0.02)
        except PermissionError:
            # Windows: the lock file of another writer is being deleted at this moment. That is contention, not a
            # reason to give up: a line without a hash would break the chain.
            if time.time() > deadline:
                break
            time.sleep(0.02)
        except OSError:
            break
    try:
        yield got
    finally:
        if got:
            for _ in range(50):  # Windows refuses the delete while another process looks at the file
                try:
                    EVENTS_LOCK.unlink()
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    time.sleep(0.02)


def log_event(ev: str, **fields) -> None:
    """Append one line to events.jsonl. It records ids, outcomes and durations, and no prompt or code text
    except the tail of a failing check that `event_output` bounded and screened (`counterexample`, `repro`).
    Each line has who ran it (actor, model, pack version) and the hash of the line before it (`prev`, `h`):
    `audit --verify` finds a line that was changed, removed or inserted.
    Set AGENT_MEMORY_EVENTS=0 to turn it off. It must never break the command that calls it."""
    if os.environ.get("AGENT_MEMORY_EVENTS", "1") == "0" or not ROOT.is_dir():
        return
    try:
        rec = {"ts": dt.datetime.now().isoformat(timespec="seconds"), "ev": ev, "session": session_id()}
        rec.update({k: v for k, v in identity().items() if v})
        if ev == "gate" and _POLICY:
            rec["policy"] = _POLICY
        rec.update({k: v for k, v in fields.items() if v is not None and v != ""})
        with events_lock() as chained:
            if EVENTS.exists() and EVENTS.stat().st_size > EVENTS_MAX:
                os.replace(EVENTS, EVENTS_OLD)
            if chained:  # two writers at the same time would give two lines with the same `prev`
                rec["prev"] = last_event_hash()
                rec["h"] = event_hash(rec)
            append_line(EVENTS, rec)
    except Exception:
        pass


def verify_events() -> tuple:
    """(lines in the chain, lines from before the chain, head hash, problems) for the run log on this machine."""
    chained, legacy, head, problems = 0, 0, "", []
    for path in (EVENTS_OLD, EVENTS):
        if not path.exists():
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if not line.strip():
                continue
            where = f"{path.name}:{n}"
            try:
                rec = json.loads(line)
                if not isinstance(rec, dict):
                    raise ValueError
            except ValueError:
                problems.append(f"{where} is not a JSON object")
                continue
            if "h" not in rec:
                if head:
                    problems.append(f"{where} has no hash: it was written outside the chain, or inserted")
                else:
                    legacy += 1  # written by a version before the chain
                continue
            if event_hash(rec) != rec["h"]:
                problems.append(f"{where} was changed after it was written")
            elif head and rec.get("prev") != head:
                problems.append(f"{where} does not follow the line before it: a line was removed or inserted")
            head = str(rec["h"])
            chained += 1
    return chained, legacy, head, problems


def stdin_ready(fd: int, timeout: float) -> bool:
    """True when a read of `fd` returns at once (data, end of file, or not a pipe). Waits at most `timeout`."""
    if os.name != "nt":
        import select
        try:
            return bool(select.select([fd], [], [], max(0.0, timeout))[0])
        except (OSError, ValueError):
            return True
    import ctypes
    import msvcrt
    try:
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(fd))
    except OSError:
        return True
    avail, end = ctypes.c_ulong(0), time.time() + timeout
    while True:
        # fails for a file or NUL, and for a pipe whose writer closed: in each case the read does not wait
        if not ctypes.windll.kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None) or avail.value:
            return True
        if time.time() >= end:
            return False
        time.sleep(0.02)


def hook_input(wait: float = 0.5) -> dict:
    """The JSON that a hook runner (Claude Code) writes on stdin. It never blocks: an agent that runs the
    command by hand sends no data, and a pipe that stays open is abandoned after `wait` seconds.
    No reader thread: on Windows a thread that waits in a read of stdin stops the process from exiting."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        fd = sys.stdin.fileno()
    except Exception:
        return {}
    chunks: List[bytes] = []
    end = time.time() + wait
    try:
        while stdin_ready(fd, end - time.time()):
            b = os.read(fd, 65536)
            if not b:
                break
            chunks.append(b)
    except Exception:
        pass
    try:
        data = json.loads(b"".join(chunks).decode("utf-8", "replace"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def safe_cmd(c: str) -> str:
    return "<redacted>" if SECRET_RE.search(c) else clean(c, 120)


REPLAY_LIMIT = 4000


def replay_cmd(c: str) -> str:
    """The command of a reproduction or of a counterexample, as the record keeps it: all of it, so that a person can
    run it again. Each display cuts it. A cut command made 28 of 104 records of one measurement not repeatable."""
    return "<redacted>" if SECRET_RE.search(c) else clean(c, REPLAY_LIMIT)


def read_jsonl(path: Path) -> List[dict]:
    if not path.is_file():
        return []
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith(("<<<<<<<", "=======", ">>>>>>>")):
            continue  # tolerate leftover conflict markers
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            print(f"warn: {path.name}:{n} is not valid JSON; skipped", file=sys.stderr)
    return out


CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]|\x1b\[[0-9;]*[A-Za-z]")


def clean(text: str, limit: int = 400) -> str:
    """Memory is untrusted input to future sessions: strip control/ANSI chars and bound each line."""
    t = CTRL_RE.sub("", str(text))
    return t if len(t) <= limit else t[: limit - 1] + "…"


def event_output(text: str, limit: int = 600) -> str:
    """The tail of a failing check, for an event that someone reads months later.

    A counterexample records the command, so what the command claimed is known; without what it printed there is
    no way to tell whether it failed for the defect it named or for something else. Our own measurement needs
    this: on 40 hard issues a `regression` counterexample was on 12 wrong patches and on 9 correct ones
    (docs/RESULTS.md), and the record alone does not say which.

    Bounded and stripped like any other memory text, and a tail that looks like a secret is dropped rather than
    written: the log is not a place for one. It never raises, because log_event must not break its caller.
    """
    try:
        tail = clean(str(text or "").strip()[-limit:], limit)
        return "(dropped: the output looks like it contains a secret)" if SECRET_RE.search(tail) else tail
    except Exception:
        return ""


def git_ok(*args: str) -> bool:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10).returncode == 0
    except Exception:
        return False
