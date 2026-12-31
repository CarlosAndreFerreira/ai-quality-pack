"""Problems of the installation and of the project files."""
import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import List, Tuple

from .base import GATE, ROOT, SETTINGS, git, hook_problems, plugin_note, plugin_root
from .runlog import clean
from .governance import LINT_RE, risk_rules


# ---------------------------------------------------------------- doctor
DOCTOR_SHOUT_RE = re.compile(r"\b(?:MUST|NEVER|ALWAYS|IMPORTANT|CRITICAL)\b")


def doctor_context_notes() -> List[str]:
    """Non-blocking hygiene notes for AGENTS.md and CLAUDE.md (placeholders, bloat, all-caps directives)."""
    notes: List[str] = []
    for name in ("AGENTS.md", "CLAUDE.md"):
        p = Path(name)
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if name == "CLAUDE.md" and text.strip() == "@AGENTS.md":
            continue
        if "<fill in>" in text:
            notes.append(f"{name} still has '<fill in>' placeholders: replace them with your project's real commands")
        lines = text.splitlines()
        words = text.split()
        if len(lines) > 150 or len(words) > 1500:
            notes.append(f"{name} is large ({len(lines)} lines, {len(words)} words): trim repo overviews and rules the agent can infer from the codebase")
        shouts = len(DOCTOR_SHOUT_RE.findall(text))
        if shouts >= 6:
            notes.append(f"{name} has {shouts} all-caps directives (MUST/NEVER/ALWAYS/IMPORTANT/CRITICAL): prefer hooks, deny rules and concise prose")
    return notes


DOCTOR_LSP_LANGS = (
    ("Python", "pyright-lsp", ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile")),
    ("TypeScript/JS", "typescript-lsp", ("tsconfig.json", "package.json")),
    ("Go", "gopls-lsp", ("go.mod",)),
    ("Rust", "rust-analyzer-lsp", ("Cargo.toml",)),
)


def doctor_lsp_notes() -> List[str]:
    """Non-blocking note suggesting Claude Code's official LSP plugins for detected languages."""
    try:
        settings_text = SETTINGS.read_text(encoding="utf-8", errors="replace") if SETTINGS.is_file() else ""
    except OSError:
        settings_text = ""
    langs: List[str] = []
    plugins: List[str] = []
    for lang, plugin, markers in DOCTOR_LSP_LANGS:
        if plugin in settings_text:
            continue
        matched = any(Path(m).is_file() for m in markers)
        if not matched and lang == "Python":
            matched = any(Path(".").glob("*.py"))
        if matched:
            langs.append(lang)
            plugins.append(plugin)
    if not langs:
        return []
    return [f"code intelligence (LSP): detected {', '.join(langs)}; consider enabling Claude Code's official LSP "
            f"plugin(s) ({', '.join(plugins)}) for live compiler/type diagnostics"]


OWN_HOOK_RE = re.compile(r"(python3?) .*(?:memory\.py start|format_on_edit\.py|gate_on_stop\.py|guard_pack_files\.py)")
HOST_HOOK_TIMEOUT = 600  # Claude Code: the limit of a command hook without `timeout`


def hook_limits(hooks: dict, gate_cfg: dict) -> List[str]:
    """Hooks that the host ends too early, or that let a call go on when they fail."""
    def ours(event: str, script: str) -> List[dict]:
        return [h for e in hooks.get(event) or [] if isinstance(e, dict) for h in e.get("hooks") or []
                if isinstance(h, dict) and script in str(h.get("command"))]
    out = []
    try:
        budget = min(int(gate_cfg.get("timeout", 900)) * max(1, len(gate_cfg.get("commands") or [])) + 60, 21000)
    except (TypeError, ValueError, AttributeError):
        budget = 0
    for h in ours("Stop", "gate_on_stop.py"):
        limit = h.get("timeout", HOST_HOOK_TIMEOUT)
        if isinstance(limit, (int, float)) and limit < budget:
            out.append(f"the Stop hook has a limit of {limit} s and the gate can take {budget} s: after the limit the agent "
                       "finishes with no gate result. Run the pack installer again, or raise `timeout` of the hook")
    if any(h.get("onFailure") != "block" for h in ours("PreToolUse", "guard_pack_files.py")):
        out.append("the guard hook has no `\"onFailure\": \"block\"`: a guard that cannot start lets the call go on. "
                   "Run the pack installer again with --with-guard")
    return out


def hook_interpreter(hooks: dict) -> Tuple[List[str], List[str]]:
    """The settings file is shared, and an install up to 0.11.9 has the Python name of the system that wrote it."""
    import shutil
    names = {m.group(1) for entries in hooks.values() for e in entries if isinstance(e, dict) for h in e.get("hooks") or []
             if isinstance(h, dict) for m in [OWN_HOOK_RE.match(str(h.get("command")))] if m}
    problems, notes = [], []
    for name in sorted(names):
        if shutil.which(name):
            notes.append(f"the hooks start with `{name}`: they do not start on a system without that name (many Linux systems "
                         "have only `python3`). Run the pack installer again")
        else:
            problems.append(f"the hooks start with `{name}`, and this system does not have it: no hook of the pack starts here. "
                            "Run the pack installer again")
    return problems, notes


def doctor_hooks() -> Tuple[List[str], List[str]]:
    """Problems and notes about the hooks of this project."""
    problems: List[str] = []
    notes: List[str] = []
    if plugin_note() and not SETTINGS.exists():
        notes.append("no hook is installed in this project, and doctor cannot see if one runs. This copy of the pack is in "
                     f"{plugin_root().as_posix()}: its hooks run only when Claude Code loads that folder as a plugin (`/hooks` "
                     "in Claude Code lists them). Without the plugin, nothing starts the gate or the guard: use "
                     "`install.py project . --with-stop-gate --with-guard`")
        notes.append("plugin hooks do not run in `claude -p --bare`: in unattended runs use `aqp-memory gated-run`")
    elif not SETTINGS.exists():
        notes.append("no .claude/settings.json: the Claude Code hooks are not installed")
    else:
        problems += hook_problems()
        try:
            hooks = json.loads(SETTINGS.read_text(encoding="utf-8")).get("hooks", {})
        except ValueError:
            hooks = {}
            problems.append(f"{SETTINGS.as_posix()} is not valid JSON")
        try:
            limits_cfg = json.loads(GATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            limits_cfg = {}
        problems += hook_limits(hooks, limits_cfg)
        for found, more in zip((problems, notes), hook_interpreter(hooks)):
            found += more
        if "gate_on_stop.py" in json.dumps(hooks.get("Stop", [])):
            notes.append("hooks do not run in `claude -p --bare`: in unattended runs use `memory.py gated-run`, and in CI run `memory.py gate` as its own step")
        else:
            notes.append("the Stop gate is not installed (`install.py project . --with-stop-gate`): the gate runs only when the agent runs it")
    return problems, notes


def cmd_doctor(a: argparse.Namespace) -> None:
    """Check that the pack can do its work in this repository. Exit 1 when something will not work."""
    import shlex
    import shutil
    problems: List[str] = []
    notes: List[str] = []
    if sys.version_info < (3, 9):
        problems.append("Python 3.9 or later is needed")
    if not git("rev-parse", "--is-inside-work-tree"):
        problems.append(f"{Path.cwd()} is not a git repository: the gate cannot see changes, and `repro` cannot run. "
                        "Is this the folder of your project?")
    if not ROOT.is_dir():
        problems.append(f"{ROOT}/ is missing: run `memory.py init`")
    else:
        gi = ROOT / ".gitignore"
        have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
        miss = [x for x in (".gate-pass", "events.jsonl", ".session", ".repro") if x not in have]
        if miss:
            problems.append(f"{gi.as_posix()} does not ignore {', '.join(miss)}: run `memory.py init`")
    hook_state, hook_notes = doctor_hooks()
    problems += hook_state
    notes += hook_notes
    if not GATE.exists():
        problems.append(f"no {GATE.as_posix()}: there is no completion gate, and `memory.py gate` fails. "
                        "Create it with {\"commands\": [...]} and commit it")
    else:
        try:
            gate_cfg = json.loads(GATE.read_text(encoding="utf-8"))
            cmds = gate_cfg.get("commands", [])
            problems += risk_rules(gate_cfg)[1]
        except (ValueError, AttributeError):
            cmds = None
            problems.append(f"{GATE.as_posix()} is not valid JSON")
        if cmds == []:
            problems.append(f"{GATE.as_posix()} has no commands")
        elif cmds and not any(LINT_RE.search(c) for c in cmds):
            notes.append("the gate has no lint or type check command: maintainers reject a change for style and conventions "
                         "also, not only for a failed test")
        for c in cmds or []:
            try:
                exe = shlex.split(c, posix=os.name != "nt")[0].strip('"')
            except (ValueError, IndexError):
                continue
            if not shutil.which(exe) and not Path(exe).exists():
                problems.append(f"gate command `{clean(c, 80)}` cannot run: `{exe}` is not installed or not on PATH")
    ignored = git("check-ignore", SETTINGS.as_posix(), GATE.as_posix()).splitlines()
    if ignored:
        notes.append(f"git ignores {', '.join(ignored)}: a commit does not have them, so they work on this computer only "
                     "(`git add -f` adds them)")
    notes += doctor_context_notes()
    notes += doctor_lsp_notes()
    for p in problems:
        print(f"PROBLEM: {p}")
    for n in notes:
        print(f"note: {n}")
    print(f"doctor: {len(problems)} problem(s), {len(notes)} note(s)")
    sys.exit(1 if problems else 0)
