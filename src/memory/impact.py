"""Which files and tests import the changed files (Python)."""
import argparse
import json
import os
import re
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from .base import ROOT, TEST_PATH_RE, git
from .workspace import changed_repo_files


# ---------------------------------------------------------------- impact map (Python)
_IMPACT_SKIP_DIRS = (".git", ".venv", "venv", "node_modules", "__pycache__")


def _norm_py_path(raw: str) -> str:
    norm = raw.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _repo_py_files() -> List[str]:
    root_prefix = ROOT.as_posix().rstrip("/") + "/"
    raw_lines = git("ls-files", "--cached", "--others", "--exclude-standard", "--", "*.py").splitlines()
    if not raw_lines and not git("rev-parse", "--is-inside-work-tree"):
        skip = set(_IMPACT_SKIP_DIRS + (ROOT.name,))
        for root_dir, dirs, files in os.walk("."):
            dirs[:] = sorted(d for d in dirs if d not in skip)
            for fname in files:
                if fname.endswith(".py"):
                    raw_lines.append(os.path.join(root_dir, fname))
    out = set()
    for line in raw_lines:
        norm = _norm_py_path(line)
        if not norm or norm.startswith(root_prefix):
            continue
        if norm.startswith((".venv/", "venv/")) or "/.venv/" in norm or "/venv/" in norm:
            continue
        if Path(norm).is_file():
            out.add(norm)
    return sorted(out)


_STMT_ATTRS = ("body", "orelse", "handlers", "finalbody", "cases")


def _package_rel_mod(path: str, base: str, all_files: set) -> str:
    parent = Path(path).parent
    while parent.as_posix() != "." and (parent / "__init__.py").as_posix() in all_files:
        parent = parent.parent
    if parent.as_posix() != "." and base:
        prefix = parent.as_posix() + "/"
        if base.startswith(prefix):
            return base[len(prefix):].replace("/", ".")
    return ""


def _py_module_names(path: str, all_files: set) -> Tuple[List[str], str]:
    stem = path[:-3]
    base = "" if stem == "__init__" else (stem[:-9] if stem.endswith("/__init__") else stem)
    stripped = base[4:].replace("/", ".") if base.startswith(("src/", "lib/")) else ""
    rel_mod = _package_rel_mod(path, base, all_files)
    names: List[str] = []
    for candidate in (base.replace("/", ".") if base else "", stripped, rel_mod):
        if candidate and candidate not in names:
            names.append(candidate)
    primary = stripped or rel_mod or (names[0] if names else "")
    return names, primary


def _add_dotted_prefixes(target: set, mod: str) -> None:
    parts = mod.split(".")
    for i in range(1, len(parts) + 1):
        target.add(".".join(parts[:i]))


def _import_snippet(text: str) -> str:
    out: List[str] = []
    depth = 0
    cont = False
    for line in text.splitlines():
        if depth > 0 or cont or "import" in line:
            out.append(line)
            depth = max(0, depth + line.count("(") - line.count(")"))
            cont = line.rstrip().endswith("\\")
    return "\n".join(out)


def _iter_import_nodes(tree, import_types: tuple) -> Iterator:
    stack = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, import_types):
            yield node
            continue
        for attr in _STMT_ATTRS:
            children = getattr(node, attr, None)
            if isinstance(children, list):
                stack.extend(children)


def _resolve_from_base(node, pkg_parts: List[str]) -> str:
    if node.level <= 0:
        return node.module or ""
    up = node.level - 1
    base_parts = pkg_parts[:len(pkg_parts) - up] if up <= len(pkg_parts) else []
    if node.module:
        base_parts = base_parts + node.module.split(".")
    return ".".join(base_parts)


def _py_imports(text: str, path: str, primary_mod: str) -> set:
    import ast
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    is_init = path == "__init__.py" or path.endswith("/__init__.py")
    if is_init:
        pkg_parts = primary_mod.split(".") if primary_mod else []
    else:
        pkg_parts = primary_mod.split(".")[:-1] if "." in primary_mod else []
    found = set()
    for node in _iter_import_nodes(tree, (ast.Import, ast.ImportFrom)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _add_dotted_prefixes(found, alias.name)
            continue
        base = _resolve_from_base(node, pkg_parts)
        if base:
            _add_dotted_prefixes(found, base)
        for alias in node.names:
            if alias.name != "*":
                found.add(f"{base}.{alias.name}" if base else alias.name)
    return found


def _build_module_index(repo_py: List[str]) -> Tuple[Dict[str, List[str]], Dict[str, str], Dict[str, List[str]]]:
    all_files = set(repo_py)
    mod_to_paths: Dict[str, List[str]] = {}
    primary_mod: Dict[str, str] = {}
    path_to_mods: Dict[str, List[str]] = {}
    for p in repo_py:
        names, primary = _py_module_names(p, all_files)
        primary_mod[p] = primary
        path_to_mods[p] = names
        for mod_name in names:
            mod_to_paths.setdefault(mod_name, []).append(p)
    return mod_to_paths, primary_mod, path_to_mods


def _wave_matcher(frontier: List[str], path_to_mods: Dict[str, List[str]]) -> Tuple[Optional[object], Tuple[str, ...]]:
    tokens = {m.rsplit(".", 1)[-1] for f in frontier for m in path_to_mods.get(f, ()) if m}
    wave_re = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in sorted(tokens)) + r")\b") if tokens else None
    init_dirs = tuple(
        "" if f == "__init__.py" else f[:-11]
        for f in frontier
        if f == "__init__.py" or f.endswith("/__init__.py")
    )
    return wave_re, init_dirs


def _file_can_import_wave(path: str, snippet: str, wave_re, init_dirs: Tuple[str, ...]) -> bool:
    if not snippet:
        return False
    if wave_re and wave_re.search(snippet):
        return True
    if init_dirs and re.search(r"\bfrom\s+\.", snippet):
        return any(not d or path.startswith(d) for d in init_dirs)
    return False


def _parsed_file_deps(path: str, primary: str, mod_to_paths: Dict[str, List[str]],
                      raw_cache: Dict[str, str]) -> set:
    text = raw_cache.get(path, "")
    return {
        dep
        for imp in _py_imports(text, path, primary)
        for dep in mod_to_paths.get(imp, ())
        if dep != path
    }


def _file_snippet(path: str, raw_cache: Dict[str, str], snip_cache: Dict[str, str]) -> str:
    if path not in snip_cache:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        raw_cache[path] = text
        snip_cache[path] = _import_snippet(text)
    return snip_cache[path]


def _expand_impact_wave(repo_py: List[str], frontier: List[str], seen: Dict[str, int],
                        index: Tuple[Dict[str, List[str]], Dict[str, str], Dict[str, List[str]]],
                        caches: Tuple[Dict[str, str], Dict[str, str], Dict[str, set]]) -> List[str]:
    mod_to_paths, primary_mod, path_to_mods = index
    raw_cache, snip_cache, parsed_deps = caches
    frontier_set = set(frontier)
    wave_re, init_dirs = _wave_matcher(frontier, path_to_mods)
    next_frontier: List[str] = []
    for p in repo_py:
        if p in seen:
            continue
        if p not in parsed_deps:
            if not _file_can_import_wave(p, _file_snippet(p, raw_cache, snip_cache), wave_re, init_dirs):
                continue
            parsed_deps[p] = _parsed_file_deps(p, primary_mod.get(p, ""), mod_to_paths, raw_cache)
        if parsed_deps[p] & frontier_set:
            next_frontier.append(p)
    return next_frontier


def python_impact(ref: str, files: Optional[List[str]] = None) -> dict:
    repo_py = _repo_py_files()
    if files:
        targets = sorted(set(_norm_py_path(f) for f in files if _norm_py_path(f).endswith(".py")))
    else:
        targets = sorted(p for p in changed_repo_files(ref) if p.endswith(".py"))
    direct_tests = [p for p in targets if TEST_PATH_RE.search(p)]
    target_sources = [p for p in targets if not TEST_PATH_RE.search(p)]
    index = _build_module_index(repo_py)
    caches: Tuple[Dict[str, str], Dict[str, str], Dict[str, set]] = ({}, {}, {})
    seen = {s: 0 for s in target_sources}
    frontier = list(target_sources)
    depth = 0
    while frontier:
        next_frontier = _expand_impact_wave(repo_py, frontier, seen, index, caches)
        depth += 1
        for nxt in next_frontier:
            seen[nxt] = depth
        frontier = next_frontier
    ordered = sorted(((p, d) for p, d in seen.items() if d > 0), key=lambda kv: (kv[1], kv[0]))
    return {
        "base": ref,
        "targets": targets,
        "changed_tests": direct_tests,
        "impacted_tests": [{"path": p, "depth": d} for p, d in ordered if TEST_PATH_RE.search(p)],
        "impacted_modules": [{"path": p, "depth": d} for p, d in ordered if not TEST_PATH_RE.search(p)],
    }


def _impact_label(depth: int) -> str:
    return "direct" if depth == 1 else f"transitive, depth {depth}"


def cmd_impact(a: argparse.Namespace) -> None:
    data = python_impact(a.base, a.file or None)
    if a.json:
        print(json.dumps(data, indent=2))
        return
    if not data["targets"]:
        print(f"impact: no changed Python files against {a.base}")
        return
    src = "specified" if a.file else f"changed against {a.base}"
    print(f"impact: {len(data['targets'])} Python file(s) ({src})")
    if data["impacted_tests"]:
        print(f"impacted tests ({len(data['impacted_tests'])}):")
        for item in data["impacted_tests"]:
            print(f"  {item['path']} ({_impact_label(item['depth'])})")
    if data["changed_tests"]:
        print(f"changed tests ({len(data['changed_tests'])}):")
        for p in data["changed_tests"]:
            print(f"  {p}")
    if data["impacted_modules"]:
        print(f"impacted modules ({len(data['impacted_modules'])}):")
        for item in data["impacted_modules"]:
            print(f"  {item['path']} ({_impact_label(item['depth'])})")
    if not data["impacted_tests"]:
        print("impact: no static Python import links to test files found (dynamic or subprocess calls are not traced)")
