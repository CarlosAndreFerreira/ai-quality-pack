#!/usr/bin/env python3
"""Run the test modules of the pack at the same time, each in its own process.

  python tests/run_parallel.py              # all modules, 5 at one time at most
  python tests/run_parallel.py --workers 3
  python tests/run_parallel.py test_gate test_install

This is for a local run before a push: the suite starts many commands (git, python), which is slow on Windows.
CI runs `python -m unittest discover -s tests`, and that command decides. CI also runs this script in one job on
Windows, because modules that run at the same time showed defects that the serial run did not. Each module makes
its own temporary directories, so the modules must not share files. Exit code 0 when each module passes.
"""
import argparse
import concurrent.futures
import os
import re
import subprocess
import sys
import time
from pathlib import Path

PACK = Path(__file__).resolve().parent.parent


def run_module(name: str) -> tuple:
    start = time.time()
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", name + ".py"], cwd=str(PACK),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return name, r.returncode, time.time() - start, (r.stdout or "") + (r.stderr or "")


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the test modules of the pack at the same time.")
    ap.add_argument("modules", nargs="*", help="module names, for example test_gate (default: each tests/test_*.py)")
    ap.add_argument("--workers", type=int, default=min(5, os.cpu_count() or 2), help="modules at one time")
    a = ap.parse_args()
    found = sorted(p.stem for p in (PACK / "tests").glob("test_*.py"))
    names = [m[:-3] if m.endswith(".py") else m for m in a.modules] or found
    unknown = [m for m in names if m not in found]
    if unknown:
        print("no such test module: " + ", ".join(unknown), file=sys.stderr)
        return 2
    start, total, failed = time.time(), 0, []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
        for name, code, seconds, out in pool.map(run_module, names):
            ran = re.search(r"^Ran (\d+) tests?", out, re.M)
            count = int(ran.group(1)) if ran else 0
            total += count
            lines = out.strip().splitlines()
            print(f"{name}: {count} tests, {seconds:.0f} s, {lines[-1] if lines else 'no output'}", flush=True)
            if code != 0 or not ran:  # a module that ran no test is a failure, not a pass
                failed.append(name)
                print(out, flush=True)
    mode = "not written" if os.environ.get("PYTHONDONTWRITEBYTECODE") else "written"
    print(f"{total} tests in {time.time() - start:.0f} s (bytecode files: {mode})")
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
