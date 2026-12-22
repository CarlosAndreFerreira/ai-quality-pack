"""Tests of the AI Quality Pack: memory.py is built from the modules in src/memory/."""
import ast
import builtins
import importlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import MEM, PACK

sys.path.insert(0, str(PACK / "src"))
import build_memory  # noqa: E402


class BuildTests(unittest.TestCase):
    def test_memory_py_is_the_result_of_the_modules(self):
        self.assertEqual(MEM.read_text(encoding="utf-8"), build_memory.build(),
                         "edit src/memory/, not memory.py, then run: python src/build_memory.py")

    def test_check_fails_for_a_built_file_that_was_edited(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            shutil.copytree(PACK / "src", root / "src", ignore=shutil.ignore_patterns("__pycache__"))
            out = root / MEM.relative_to(PACK)
            out.parent.mkdir(parents=True)
            build = lambda *a: subprocess.run([sys.executable, str(root / "src/build_memory.py"), *a], capture_output=True, text=True)
            self.assertEqual(build().returncode, 0)
            self.assertEqual(build("--check").returncode, 0)
            out.write_text(out.read_text(encoding="utf-8") + "x = 1\n", encoding="utf-8")
            r = build("--check")
            self.assertEqual(r.returncode, 1)
            self.assertIn("Edit the modules", r.stderr)

    def test_a_module_imports_only_from_the_modules_above_it(self):
        for i, name in enumerate(build_memory.MODULES):
            tree = ast.parse((build_memory.SRC / f"{name}.py").read_text(encoding="utf-8"))
            local = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level}
            self.assertEqual(local - set(build_memory.MODULES[:i]), set(), name)

    def test_each_module_imports_each_name_that_it_uses(self):
        # In the built file each name is there, so a missing import would show only in an editor or a linter.
        for name in build_memory.MODULES:
            module = importlib.import_module(f"memory.{name}")
            known = set(vars(module)) | set(dir(builtins))
            codes, missing = [compile(Path(module.__file__).read_text(encoding="utf-8"), name, "exec")], set()
            while codes:
                code = codes.pop()
                codes += [c for c in code.co_consts if hasattr(c, "co_code")]
                missing |= {n for n in _global_names(code) if n not in known}
            self.assertEqual(missing, set(), name)


def _global_names(code):
    import dis
    return {i.argval for i in dis.get_instructions(code) if i.opname in ("LOAD_GLOBAL", "LOAD_NAME")}


if __name__ == "__main__":
    unittest.main()
