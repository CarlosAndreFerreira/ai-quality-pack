"""The mutation tool of the project on the changed lines."""
import argparse
import contextlib
import json
import subprocess
import sys
import time
from pathlib import Path

from .base import GATE, MUTANTS, ROOT, die, ensure
from .runlog import clean, log_event, safe_cmd
from .workspace import gate_config, resolve_gate_ref, workspace_hash
from .repro import run_check


# ---------------------------------------------------------------- mutation check
def cmd_mutants(a: argparse.Namespace) -> None:
    import tempfile
    """Run the mutation tool of the project on the lines that the change touched: do the tests catch a wrong version?

    The pack has no mutation engine. `"mutation_command"` in the gate file names the tool, with `{diff}` for the path
    of a diff file, for example `cargo mutants --in-diff {diff}`. Exit code 0 of the tool means that each mutant was
    caught. The command comes from the gate file of the base, as the gate commands do.
    """
    ensure()
    if a.check:
        ok = mutants_state() == "pass"
        print("mutants: passed for this workspace" if ok else "mutants: no pass for this workspace")
        sys.exit(0 if ok else 1)
    ref = resolve_gate_ref(a.base)[0]
    cfg = gate_config(ref)[0] if GATE.exists() else {}
    cmd = str(cfg.get("mutation_command") or "")
    if not cmd:
        on_disk = ""
        with contextlib.suppress(OSError, ValueError):
            on_disk = str(json.loads(GATE.read_text(encoding="utf-8")).get("mutation_command") or "")
        if on_disk:  # the same rule as for the gate commands: an edit that is not committed does not count
            die(f'{GATE.as_posix()} on disk has a "mutation_command", and the version of {ref[:12]} has none. The command comes '
                "from the committed gate file, as the gate commands do. A person reviews and commits the gate file; then run again")
        die(f'no "mutation_command" in {GATE.as_posix()}. Example for Rust: "cargo mutants --in-diff {{diff}}"')
    diff = subprocess.run(["git", "diff", "--no-renames", ref, "--", ".", f":(exclude){ROOT.as_posix()}"],
                          capture_output=True, timeout=60).stdout
    if not diff.strip():
        print(f"mutants: no tracked change against {ref[:12]}: nothing to mutate")
        return
    import tempfile
    timeout = int(cfg.get("mutation_timeout", 3600))
    with tempfile.TemporaryDirectory(prefix="mutants-") as tmp:
        path = Path(tmp) / "change.diff"
        path.write_bytes(diff)
        t0 = time.time()
        rc, out = run_check(cmd.replace("{diff}", f'"{path.as_posix()}"'), Path("."), timeout)
    result = "pass" if rc == 0 else "fail"
    with contextlib.suppress(OSError):
        MUTANTS.write_text(json.dumps({"hash": workspace_hash(), "result": result, "rc": rc}) + "\n", encoding="utf-8")
    log_event("mutants", result=result, rc=rc, seconds=round(time.time() - t0, 1), cmd=safe_cmd(cmd))
    if rc == 0:
        print("mutants PASSED: the tool reports that the tests caught each mutant of the changed lines")
        return
    print(f"mutants FAILED (exit code {'timeout' if rc is None else rc}): mutants that the tests did not catch, or an error of the tool. "
          "A mutant that lives is a wrong version of the code that the tests accept.\n" + clean(out.strip()[-int(cfg.get('max_output', 3000)):], 3000))
    sys.exit(1)


def mutants_state() -> str:
    """"pass" or "fail" when the mutation tool ran for exactly this workspace, else ""."""
    try:
        rec = json.loads(MUTANTS.read_text(encoding="utf-8"))
        return str(rec.get("result") or "") if rec.get("hash") == workspace_hash() else ""
    except (OSError, ValueError):
        return ""
