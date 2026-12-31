#!/usr/bin/env python3
"""memory.py v3 — file-based agent memory for long-horizon work (stdlib only, Python 3.9+).

Sources of the design:
  * Anthropic, "Effective harnesses for long-running agents" (2025): progress file, JSON feature
    list with `passes` flags, git log, startup ritual, one feature per session.
  * Anthropic, "Harness design for long-running application development" (2026): acceptance
    criteria ("sprint contract") agreed before coding; a separate, skeptical evaluator decides PASS.
  * DeepSeek Harness Super-agent (2026): work items with IDs linked to each other ("chain of
    recall"), isolated workers (here: git worktrees), recovery after interruption, and a
    "needs a person" queue shown first.
  * ACE — Agentic Context Engineering (ICLR 2026): itemised playbook entries with helpful/harmful
    counters, incremental delta updates (never full rewrites), de-duplication.

Files (default dir .agent-memory/, override with AGENT_MEMORY_DIR):
  progress.md      human log, append-only (`compact` archives old entries)
  features.json    [{id, description, criteria[], passes, evidence, verified_by, updated}]
  lessons.jsonl    playbook items; duplicate keys are merged on read (git merge=union safe)
  tasks.jsonl      append-only task events; current state = fold of events (crash/merge safe)
  proposals/       skill-update proposals (skill-evolve)
  events.jsonl     run log (git-ignored): session starts, gate runs, feature gradings, lesson votes, Stop-hook
                   blocks and releases, each with the agent session id. `memory.py stats` summarises it.

Run `memory.py <command> --help`. Never store secrets or personal data here.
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

import argparse
import contextlib
import datetime as dt
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple
