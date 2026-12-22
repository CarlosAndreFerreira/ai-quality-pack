"""Complexity of the changed functions and changes of the public API (Python, with `ast`)."""
import argparse
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

from .base import ROOT, TEST_PATH_RE, git
from .runlog import clean


# ---------------------------------------------------------------- complexity of the change (Python)
def py_complexity(source: str) -> Dict[str, int]:
    """Cyclomatic complexity of each function: 1 + branches. An approximation; a linter may differ by 1 or 2."""
    import ast
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return {}
    out: Dict[str, int] = {}
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)

    def count(node) -> int:
        n = 0
        for child in ast.iter_child_nodes(node):
            if isinstance(child, funcs + (ast.Lambda, ast.ClassDef)):
                continue  # counted on its own
            if isinstance(child, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.comprehension)):
                n += 1
            elif isinstance(child, ast.BoolOp):
                n += len(child.values) - 1
            elif type(child).__name__ == "match_case":
                n += 1
            n += count(child)
        return n

    def walk(node, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, funcs):
                name = f"{prefix}{child.name}"
                out[name] = 1 + count(child)
                walk(child, name + ".")
            elif isinstance(child, ast.ClassDef):
                walk(child, f"{prefix}{child.name}.")
            else:
                walk(child, prefix)

    walk(tree, "")
    return out


def complexity_findings(ref: str, limit: int) -> List[str]:
    """Functions that the change made more complex than `limit`. A function that was already over the limit and did
    not grow is not reported: the check is about this change, not about the old code."""
    out: List[str] = []
    changed = git("diff", "--name-only", "--no-renames", ref, "--", "*.py").splitlines()
    changed += [f for f in git("ls-files", "-o", "--exclude-standard", "--", "*.py").splitlines()]
    for path in sorted(set(changed)):
        p = Path(path)
        if not p.is_file() or path.startswith(ROOT.as_posix() + "/"):
            continue
        try:
            new = py_complexity(p.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        r = subprocess.run(["git", "show", f"{ref}:./{path}"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        old = py_complexity(r.stdout) if r.returncode == 0 else {}
        for name, c in sorted(new.items()):
            if c > limit and c > old.get(name, 0):
                was = f"was {old[name]}" if name in old else "new function"
                out.append(f"{path}: `{name}` has complexity {c} (limit {limit}, {was})")
    return out


def cmd_complexity(a: argparse.Namespace) -> None:
    found = complexity_findings(a.base, a.max)
    for f in found:
        print(f"complexity: {f}")
    print(f"complexity: {len(found)} function(s) over the limit of {a.max} in the change against {a.base} (Python files only)")
    sys.exit(1 if found else 0)


# ---------------------------------------------------------------- public API stability (Python)
def _py_default(node) -> str:
    import ast
    try:
        return clean(ast.unparse(node), 20)
    except Exception:
        return "..."


def _py_sig(args) -> str:
    pos = list(getattr(args, "posonlyargs", [])) + list(args.args)
    defs = [None] * (len(pos) - len(args.defaults)) + list(args.defaults)
    parts = [f"{p.arg}={_py_default(d)}" if d is not None else p.arg for p, d in zip(pos, defs)]
    if getattr(args, "posonlyargs", None):
        parts.insert(len(args.posonlyargs), "/")
    if args.vararg:
        parts.append(f"*{args.vararg.arg}")
    elif args.kwonlyargs:
        parts.append("*")
    for p, d in zip(args.kwonlyargs, args.kw_defaults):
        parts.append(f"{p.arg}={_py_default(d)}" if d is not None else p.arg)
    if args.kwarg:
        parts.append(f"**{args.kwarg.arg}")
    return "(" + ", ".join(parts) + ")"


def py_public_signatures(source: str) -> Dict[str, str]:
    """Map public Python function/method names to formatted signatures (ignores annotations)."""
    import ast
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return {}
    out: Dict[str, str] = {}
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in tree.body:
        if isinstance(node, funcs) and not node.name.startswith("_"):
            out[node.name] = _py_sig(node.args)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            for m in node.body:
                if isinstance(m, funcs) and (not m.name.startswith("_") or m.name == "__init__"):
                    out[f"{node.name}.{m.name}"] = _py_sig(m.args)
    return out


def api_changes(ref: str) -> List[str]:
    """Removed or re-typed-signature public Python functions/methods compared with `ref` (excludes tests)."""
    out: List[str] = []
    changed = git("diff", "--name-only", "--no-renames", ref, "--", "*.py").splitlines()
    for path in sorted(set(changed)):
        if not path or path.startswith(ROOT.as_posix() + "/") or TEST_PATH_RE.search(path):
            continue
        r = subprocess.run(["git", "show", f"{ref}:./{path}"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            continue
        old = py_public_signatures(r.stdout)
        p = Path(path)
        new = py_public_signatures(p.read_text(encoding="utf-8")) if p.is_file() else {}
        for name in sorted(old):
            if name not in new:
                out.append(f"{path}: public API removed `{name}{old[name]}`")
            elif new[name] != old[name]:
                out.append(f"{path}: public signature changed `{name}{old[name]}` -> `{name}{new[name]}`")
    return out


def evidence_api_lines(ref: str) -> List[str]:
    return [f"- Public API: {clean(x, 160)}" for x in api_changes(ref)[:6]]
