"""Open a draft pull request with the evidence block."""
import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

from .base import GATE, die, ensure, git
from .runlog import clean, log_event
from .workspace import GENERATED_RE, load_config, untracked_files
from .evidence import evidence_report


# ---------------------------------------------------------------- draft pull request
def gh(*args: str, check: bool = True) -> str:
    """Runs the GitHub CLI (`AGENT_GH` names another command, for example in a test)."""
    import shlex
    cmd = shlex.split(os.environ.get("AGENT_GH", "gh"), posix=os.name != "nt")
    try:
        r = subprocess.run([c.strip('"') for c in cmd] + list(args), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        die(f"the GitHub CLI did not run ({e}). Install `gh` and log in, or open the pull request by hand with `memory.py evidence`.")
    if check and r.returncode != 0:
        die(f"`gh {' '.join(args[:3])}` failed: {clean(r.stderr or r.stdout, 300)}", 1)
    return r.stdout


def pr_needs_a_clean_tree() -> None:
    """A pull request holds commits: work that is not committed stops it. Generated files that git does not track
    (bytecode) do not stop it; they are named, because they are not in the pull request."""
    dirty = [l for l in git("status", "--porcelain").splitlines()
             if l.strip() and not (l.startswith("?? ") and GENERATED_RE.search(l[3:].strip().strip('"').replace("\\", "/")))]
    if dirty:
        die("there are changes that are not committed: commit the work first, the pull request holds commits")
    made = untracked_files(generated=True)
    if made:
        print(f"pr: {len(made)} generated file(s) that git does not track are not in the pull request "
              "(`__pycache__`, `.pyc`). Put them in .gitignore")


def pr_evidence(a: argparse.Namespace, base: str) -> Tuple[str, List[str], str]:
    """Return (evidence_text, unverified_gaps, review_risk) from --evidence-file or a fresh gate run."""
    if a.evidence_file:
        # A pipeline ran the gate in another job, without write access, and gives its evidence here. This job then
        # runs no code of the change. The caller answers for the gate result: use it only after a green gate.
        text = Path(a.evidence_file).read_text(encoding="utf-8", errors="replace").strip()
        if "## Verification evidence" not in text:
            die(f"{a.evidence_file} is not an evidence block of `memory.py evidence`")
        m = re.search(r"Review risk: (HIGH|MEDIUM|LOW)", text)
        risk = m.group(1) if m else "UNKNOWN"
        tail = text.split("### Not verified", 1)[1] if "### Not verified" in text else ""
        gaps = [l for l in tail.splitlines() if l.startswith("- ") and not l.startswith("- nothing")]
        return text, gaps, risk
    if not GATE.exists():
        die(f"no {GATE}: a pull request needs a gate that passed. Create it with {{\"commands\": [...]}}")
    g = subprocess.run([sys.executable, str(Path(__file__).resolve()), "gate", "--ref", base], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if g.returncode != 0:
        print((g.stdout + g.stderr).strip())
        log_event("pr", result="refused-red-gate")
        print("pr: the gate is red. No pull request was opened.")
        sys.exit(1)
    text, gaps, _warnings, risk = evidence_report(base, a.cost_usd)
    return text, gaps, risk


def pr_check_duplicate(branch: str, issue: str) -> None:
    """Exit with code 3 when an open pull request already covers the branch or issue."""
    try:
        open_prs = json.loads(gh("pr", "list", "--state", "open", "--limit", "200", "--json", "number,title,headRefName,body,url") or "[]")
    except ValueError:
        open_prs = []
    closes = re.compile(rf"(close[sd]?|fix(e[sd])?|resolve[sd]?)\s+#{re.escape(issue)}\b", re.I) if issue else None
    dup = [p for p in open_prs if p.get("headRefName") == branch
           or (closes and (closes.search(p.get("body") or "") or re.search(rf"#{re.escape(issue)}\b", p.get("title") or "")))]
    if dup:
        for p in dup[:5]:
            print(f"pr: an open pull request covers this already: #{p.get('number')} {clean(p.get('title') or '', 80)} {p.get('url') or ''}")
        log_event("pr", result="refused-duplicate")
        print("pr: no pull request was opened. Add your commits to the open one, or close it first.")
        sys.exit(3)


def cmd_pr(a: argparse.Namespace) -> None:
    import tempfile
    """Open a draft pull request with the evidence block, only after a green gate. It never merges.

    Order: clean tree, own branch, gate, duplicate check, push, draft PR. A person reviews and merges.
    """
    ensure()
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    base = a.base or (git("symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip() or "origin/main")
    base_name = base.split("/", 1)[1] if base.startswith("origin/") else base
    if not branch or branch in ("HEAD", base_name, "main", "master"):
        die(f"the work is on `{branch or '?'}`: put it on its own branch first (one issue, one branch, one pull request)")
    pr_needs_a_clean_tree()
    if not git("log", "--oneline", f"{base}..HEAD").strip():
        die(f"`{branch}` has no commit that `{base}` does not have")
    text, gaps, risk = pr_evidence(a, base)
    issue = str(a.issue) if a.issue else ""
    if not a.dry_run or os.environ.get("AGENT_GH"):
        pr_check_duplicate(branch, issue)
    body = text + "\n\n" + (f"Closes #{issue}\n\n" if issue else "") + \
        "Opened as a draft by an agent run. A person reviews it and merges it; the agent does not merge.\n" + \
        (f"Provenance: {load_config()['provenance_trailer']}\n" if load_config().get("provenance_trailer") else "")
    if a.dry_run:
        print(f"pr (dry run): would push `{branch}` and open a draft pull request into `{base_name}` with this text:\n\n{body}")
        return
    push = subprocess.run(["git", "push", "-u", "origin", branch], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if push.returncode != 0:
        die(f"`git push` failed: {clean(push.stderr, 300)}", 1)
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
        fh.write(body)
    try:
        url = gh("pr", "create", "--draft", "--base", base_name, "--head", branch, "--title", a.title, "--body-file", fh.name).strip()
    finally:
        with contextlib.suppress(OSError):
            os.unlink(fh.name)
    log_event("pr", result="opened", risk=risk, gaps=len(gaps), url=clean(url.splitlines()[-1] if url else "", 200))
    print(f"pr: draft pull request opened ({risk} review risk, {len(gaps)} item(s) not verified): {url.splitlines()[-1] if url else ''}")
