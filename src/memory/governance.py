"""Secrets, provenance, audit, and the risk rules of the project."""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Iterator, List, Optional

from .base import (
    EVENTS, EVENTS_OLD, GATE, RISK_WAIVERS, ROOT, append_line, atomic_write, die, ensure, git, guard_secrets,
    locked, now)
from .runlog import clean, identity, log_event, read_jsonl, verify_events
from .records import is_human
from .workspace import (
    CONFIG, change_size, changed_repo_files, gate_config, load_config, resolve_gate_ref, untracked_files)


# ---------------------------------------------------------------- governance: secrets, provenance, audit
SECRET_RULES = (
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS access key id", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("API key (sk-...)", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("JSON web token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
)
SECRET_ASSIGN = re.compile(r"(?i)\b(pass(?:word|wd)?|secret|api[_-]?key|access[_-]?key|auth[_-]?token|token)\b[\"']?\s*[:=]\s*[\"']([^\"'\s]{8,})[\"']")
SECRET_PLACEHOLDER = re.compile(r"(?i)example|sample|dummy|placeholder|change[_-]?me|your[_-]|xxxx|\*{4}|<[^>]+>|\$\{|\{\{|test|fake|redacted|0000|1234")
SECRET_ALLOW = "pack:allow-secret"


LINT_RE = re.compile(r"\b(ruff|flake8|pylint|pyright|mypy|eslint|tsc|biome|prettier|black|clippy|vet|golangci-lint|staticcheck|"
                     r"rubocop|checkstyle|ktlint|shellcheck|fmt)\b", re.I)


def secret_in(line: str) -> str:
    """Name of the rule that the line matches, or ''. The value is never returned."""
    if SECRET_ALLOW in line:
        return ""
    for name, rx in SECRET_RULES:
        if rx.search(line):
            return name
    m = SECRET_ASSIGN.search(line)
    if m:
        value = m.group(2)
        mixed = sum(bool(re.search(c, value)) for c in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]")) >= 2
        if mixed and not SECRET_PLACEHOLDER.search(value):
            return "password, token or key in an assignment"
    return ""


def added_lines(ref: str) -> Iterator[tuple]:
    """(path, line number, text) of each line that the change added: tracked changes since ref, and new files."""
    cur, n = "", 0
    for line in git("diff", "-U0", "--no-renames", ref, "--", ".", f":(exclude){ROOT.as_posix()}").splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and cur:
            yield cur, n, line[1:]
            n += 1
    for f in sorted(untracked_files()):
        p = Path(f)
        if f.startswith(ROOT.as_posix() + "/") or not p.is_file() or p.stat().st_size > 1_000_000:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            yield f, i, line


def scan_secrets(ref: str) -> List[str]:
    """Lines that the change added and that look like a secret: `path:line: rule`. Tracked changes since ref, and new files."""
    out: List[str] = []
    for path, n, text in added_lines(ref):
        rule = secret_in(text)
        if rule:
            out.append(f"{path}:{n}: {rule}")
    return out


# ---------------------------------------------------------------- risk rules of the project
def risk_rules(cfg: dict) -> tuple:
    """(rules, problems) from "risk_rules" in the gate file. A rule: {"name", "path" and/or "diff" (regular expressions),
    "why", "block"}. `path` is for the changed paths, `diff` for the lines that the change added."""
    raw = cfg.get("risk_rules") or []
    if not isinstance(raw, list):
        return [], ['"risk_rules" in the gate file must be a list']
    rules, problems, seen = [], [], set()
    for i, r in enumerate(raw, 1):
        name = str(r.get("name") or "") if isinstance(r, dict) else ""
        if not re.fullmatch(r"[\w.-]{1,60}", name):
            problems.append(f'risk rule {i} needs a "name" (letters, digits, `.`, `_`, `-`)')
            continue
        if name in seen:
            problems.append(f"risk rule `{name}` is in the gate file two times")
            continue
        seen.add(name)
        if not (r.get("path") or r.get("diff")):
            problems.append(f'risk rule `{name}` needs a "path" or a "diff" pattern')
            continue
        try:
            path = re.compile(str(r["path"])) if r.get("path") else None
            diff = re.compile(str(r["diff"])) if r.get("diff") else None
        except re.error as e:
            problems.append(f"risk rule `{name}`: the pattern is not valid ({e})")
            continue
        rules.append({"name": name, "path": path, "diff": diff, "block": r.get("block") is True,
                      "why": clean(str(r.get("why") or "a rule of this project"), 200)})
    return rules, problems


def risk_matches(ref: str, cfg: Optional[dict] = None) -> tuple:
    """(matches, problems): the risk rules of the project that the change against ref matches.

    The rules come from the gate file of `ref`, as the commands do: the agent cannot remove a rule in its own change.
    A match has `waived`: the record of a person who reviewed exactly these lines and wrote why no more review is necessary.
    """
    import hashlib
    if cfg is None:
        if not GATE.exists():
            return [], []
        try:
            cfg = gate_config(ref)[0]
        except (OSError, ValueError):
            return [], []
    rules, problems = risk_rules(cfg if isinstance(cfg, dict) else {})
    if not rules:
        return [], problems
    paths = sorted(set(change_size(ref)[2]) | set(changed_repo_files(ref)))
    added = [(p.replace("\\", "/"), n, t) for p, n, t in added_lines(ref)]
    waivers = {(w.get("rule"), w.get("key")): w for w in read_jsonl(RISK_WAIVERS)}
    out = []
    for r in rules:
        if r["diff"]:
            hits = [(p, n, t) for p, n, t in added if (not r["path"] or r["path"].search(p)) and r["diff"].search(t[:2000])]
            where = [f"{p}:{n}" for p, n, _ in hits]
            basis = [f"{p}\0{t.strip()}" for p, _, t in hits]
        else:
            where = [p for p in paths if r["path"].search(p)]
            basis = where + [f"{p}\0{t.strip()}" for p, _, t in added if p in set(where)]
        if not where:
            continue
        # the waiver is for these lines: a new matching line needs a new review
        key = hashlib.sha256("\n".join([r["name"]] + sorted(set(basis))).encode("utf-8")).hexdigest()[:16]
        out.append({"name": r["name"], "why": r["why"], "block": r["block"], "where": where, "key": key,
                    "waived": waivers.get((r["name"], key))})
    return out, problems


def risk_line(m: dict) -> str:
    where = ", ".join(clean(w, 80) for w in m["where"][:5]) + (f" and {len(m['where']) - 5} more" if len(m["where"]) > 5 else "")
    if m["waived"]:
        w = m["waived"]
        return (f"risk rule `{m['name']}` ({where}): more review waived by {clean(str(w.get('by') or '?'), 80)}: "
                f"{clean(str(w.get('reason') or ''), 200)}")
    return f"risk rule `{m['name']}` matched ({where}): {m['why']}"


def cmd_risk(a: argparse.Namespace) -> None:
    """The risk rules of the project against the current change; `waive` records why a person needs no more review."""
    ensure()
    ref = resolve_gate_ref(a.base)[0]
    matches, problems = risk_matches(ref)
    if a.action == "waive":
        if not a.rule or not a.reason or len(a.reason.strip()) < 10:
            die("risk waive needs --rule and --reason (the reason in 10 characters or more)")
        if not is_human():
            die("a person waives a risk rule, in a terminal, after the review. Tell the user to run: "
                f"memory.py risk waive --rule {a.rule} --reason \"...\"")
        guard_secrets(a.reason)
        m = next((x for x in matches if x["name"] == a.rule), None)
        if m is None:
            die(f"risk rule `{a.rule}` does not match the current change: there is nothing to waive")
        if m["waived"]:
            print(f"risk: {risk_line(m)}")
            return
        rec = {"rule": m["name"], "key": m["key"], "reason": clean(a.reason.strip(), 300), "at": now(),
               "by": identity().get("actor") or "?", "where": m["where"][:10]}
        with locked():
            append_line(RISK_WAIVERS, rec)
        log_event("risk", action="waive", rule=m["name"], key=m["key"])
        print(f"risk: `{m['name']}` waived for these lines. Commit {RISK_WAIVERS.as_posix()}: "
              "the reviewer of the pull request sees the reason.")
        return
    open_ = [m for m in matches if not m["waived"]]
    if a.json:
        print(json.dumps({"base": ref, "matches": matches, "problems": problems, "open": len(open_)}, indent=2))
    else:
        for p in problems:
            print(f"risk WARNING: {p}")
        for m in matches:
            print(f"risk: {risk_line(m)}")
        print(f"risk: {len(open_)} rule(s) ask for a careful review, {len(matches) - len(open_)} waived, against {ref[:12]}")
    if a.strict and (open_ or problems):
        sys.exit(1)


def cmd_secrets(a: argparse.Namespace) -> None:
    found = scan_secrets(a.base)
    for f in found[:50]:
        print(f"secret scan: {f}")
    print(f"secret scan: {len(found)} line(s) that look like a secret in the change against {a.base}"
          + (f". Remove the value and rotate it. A false alarm: put `{SECRET_ALLOW}` on the line." if found else ""))
    sys.exit(1 if found else 0)


def cmd_provenance(a: argparse.Namespace) -> None:
    """A commit trailer that marks work of an agent. Off until a person sets it; the text is the project's choice."""
    ensure()
    cfg = load_config()
    if a.set is not None or a.off:
        if a.set is not None and not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*: \S.*", a.set):
            die("the trailer has the form `Key: value`, for example `Assisted-by: AI coding agent`")
        cfg["provenance_trailer"] = "" if a.off else a.set
        atomic_write(CONFIG, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
        print("provenance: off" if a.off else f"provenance: each agent commit carries the trailer `{a.set}`")
        return
    trailer = str(cfg.get("provenance_trailer") or "")
    if a.check:
        if not trailer:
            print("provenance: off (nothing to check)")
            return
        missing = []
        for rec in git("log", "--format=%h%x00%s%x00%B%x01", f"{a.check}..HEAD").split("\x01"):
            parts = rec.strip("\n").split("\x00")
            if len(parts) == 3 and trailer.lower() not in parts[2].lower():
                missing.append(f"{parts[0]} {clean(parts[1], 70)}")
        for m in missing:
            print(f"provenance: commit without the trailer: {m}")
        print(f"provenance: {len(missing)} commit(s) since {a.check} without `{trailer}`")
        sys.exit(1 if missing else 0)
    print(trailer if trailer else "provenance: off (set it with `memory.py provenance --set \"Assisted-by: AI coding agent\"`)")


AUDIT_EVENTS = ("session_start", "gate", "gated-run", "stop", "feature", "repro", "pr", "triage", "guard_block", "guard_mark")


def cmd_audit(a: argparse.Namespace) -> None:
    """The run log as an audit record: who ran what, with which result. `--out` writes it for an archive (CI artifact).
    `--verify` checks the hash chain of the local run log; `--head` is the head that an earlier run printed."""
    ensure()
    import hashlib
    chained, legacy, head, problems = verify_events()
    if a.head and a.head != head:
        problems.append(f"the head is {head or 'empty'}, not {a.head}: lines were removed at the end, or the log was written again")
    if a.verify:
        for pr in problems[:20]:
            print(f"audit PROBLEM: {pr}")
        print(f"audit chain: {'BROKEN' if problems else 'ok'} · {chained} lines in the chain"
              + (f" · {legacy} older lines without a hash" if legacy else "") + (f" · head {head}" if head else ""))
        sys.exit(1 if problems else 0)
    cut = (dt.datetime.now() - dt.timedelta(days=a.days)).isoformat(timespec="seconds")
    evs = [e for p in (EVENTS_OLD, EVENTS) for e in read_jsonl(p) if str(e.get("ts", "")) >= cut and e.get("ev") in AUDIT_EVENTS]
    body = "".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in evs)
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if a.out:
        Path(a.out).write_bytes(body.encode("utf-8"))  # bytes: the checksum below is the checksum of the file
    from collections import Counter
    kinds = Counter(f"{e.get('ev')}:{e.get('result') or e.get('outcome') or '-'}" for e in evs)
    print(f"audit: {len(evs)} events in the last {a.days} days, {len({e.get('session') for e in evs if e.get('session')})} sessions")
    for k, n in sorted(kinds.items()):
        print(f"  {n:>4}  {k}")
    print(f"audit: sha256 {digest}" + (f" · written to {a.out}" if a.out else ""))
    print(f"audit chain: {'BROKEN (run audit --verify)' if problems else 'ok'}" + (f" · head {head}" if head else ""))
