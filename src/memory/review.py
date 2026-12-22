"""The review state of a feature: votes, open questions, who decided."""
from typing import List, Optional

from .base import GATE
from .runlog import git_ok
from .workspace import RISK_PATHS, change_size, changed_repo_files, gate_config, load_config, resolve_gate_ref
from .governance import risk_matches
from .gate import test_changes


# ---------------------------------------------------------------- review state of a feature
RISK_LINES_HIGH, RISK_LINES_MEDIUM, RISK_FILES_MEDIUM = 400, 100, 5


def _diff_has_high_risk_changes(ref: str) -> bool:
    _, lines, paths = change_size(ref)
    if lines > RISK_LINES_HIGH:
        return True
    all_paths = set(paths) | set(changed_repo_files(ref))
    if any(rx.search(p) for rx, _ in RISK_PATHS for p in all_paths):
        return True
    if test_changes(ref):
        return True
    if GATE.exists() and gate_config(ref)[1]:
        return True
    if any(not m["waived"] for m in risk_matches(ref)[0]):
        return True
    return False


def required_evaluator_runs(cfg: Optional[dict] = None, ref: Optional[str] = None) -> int:
    cfg = load_config() if cfg is None else cfg
    raw = cfg.get("evaluator_runs", 1)
    if isinstance(raw, str) and raw.strip().lower() == "auto":
        r = ref
        if r is None:
            r = resolve_gate_ref(None)[0] if git_ok("rev-parse", "--verify", "HEAD") else "HEAD"
        return 3 if _diff_has_high_risk_changes(r) else 1
    if isinstance(raw, bool):
        return 1
    try:
        n = int(raw)
        return n if n >= 1 else 1
    except (TypeError, ValueError):
        return 1


def aggregate_feature_votes(votes: List[dict], current_hash: str, req: int) -> dict:
    """Apply the asymmetric rule to votes matching `current_hash`: PASS only on `req` unanimous PASS votes."""
    valid = [v for v in (votes or []) if v.get("hash") == current_hash]
    n_pass = sum(1 for v in valid if v.get("verdict") == "PASS")
    n_fail = sum(1 for v in valid if v.get("verdict") == "FAIL")
    n_unk = sum(1 for v in valid if v.get("verdict") == "UNKNOWN")
    stale = len(votes or []) - len(valid)
    majority_fail = (req // 2) + 1
    split = (n_pass > 0 and n_fail > 0) or (len(valid) >= req and n_pass < req and n_fail < majority_fail)
    if n_pass >= req and n_fail == 0 and n_unk == 0:
        status = "PASS"
    elif n_fail >= majority_fail:
        status = "FAIL"
    elif split:
        status = "UNKNOWN"
    else:
        status = "PENDING"
    return {"status": status, "split": split, "pass": n_pass, "fail": n_fail, "unknown": n_unk,
            "total": len(valid), "stale": stale, "required": req, "valid": valid}


def open_questions(f: dict) -> List[str]:
    """The questions about the requirement of this feature that no person answered."""
    return [str(x.get("q", "")) for x in f.get("questions") or [] if not x.get("answer")]


def decided_by(rec: dict) -> str:
    """Who decided and when, for a line of a sheet or of the evidence: `ana, 2026-11-18 09:46`."""
    return ", ".join(x for x in (str(rec.get("by") or ""), str(rec.get("at") or "?")) if x)


def tests_confirmed(f: dict) -> bool:
    """A person confirmed the tests of this feature as they are recorded now."""
    c = f.get("tests_confirmed") or {}
    return bool(f.get("recorded_tests")) and sorted(c.get("tests") or []) == sorted(f.get("recorded_tests") or [])
