"""Ratchet giữ vệ sinh import: không `import *`, không `except: pass` im lặng, không chu trình."""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import ast
import importlib
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PACKAGES = ("core", "economy", "community", "services", "dashboard", "shared", "scripts")
# Mức trần hiện tại (T10.3): chỉ được giảm, không được tăng. Mục tiêu dài hạn: < 100.
MAX_IN_FUNCTION_IMPORTS = 185


def _py_files() -> list[pathlib.Path]:
    out: list[pathlib.Path] = []
    for pkg in PACKAGES:
        out.extend(sorted((ROOT / pkg).glob("*.py")))
    out.append(ROOT / "main.py")
    return [p for p in out if p.is_file()]


def _parse(path: pathlib.Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


class TestImportHygiene(unittest.TestCase):
    def test_khong_con_import_sao(self):
        offenders = []
        for path in _py_files():
            for node in ast.walk(_parse(path)):
                if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(offenders, [], f"Còn import * tại: {offenders}")

    def test_khong_con_except_pass_im_lang(self):
        offenders = []
        allowed = {"KeyboardInterrupt", "SystemExit", "GeneratorExit"}
        for path in _py_files():
            for node in ast.walk(_parse(path)):
                if not isinstance(node, ast.ExceptHandler):
                    continue
                body = [n for n in node.body if not isinstance(n, ast.Expr)]
                if len(body) != 1 or not isinstance(body[0], ast.Pass):
                    continue
                names = []
                if node.type is None:
                    names = ["bare"]
                else:
                    t = node.type
                    names = [t.id] if isinstance(t, ast.Name) else [getattr(x, "id", "") for x in getattr(t, "elts", [])]
                if set(names) & allowed:
                    continue
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(offenders, [], f"Còn except ...: pass tại: {offenders}")

    def test_khong_co_chu_trinh_import(self):
        mods = []
        for path in _py_files():
            if path.name == "main.py":
                continue
            rel = path.relative_to(ROOT).with_suffix("")
            mods.append(".".join(rel.parts))
        failed = []
        for mod in mods:
            try:
                importlib.import_module(mod)
            except Exception as exc:  # pragma: no cover - chỉ chạy khi có hồi quy
                failed.append(f"{mod}: {type(exc).__name__}: {exc}")
        self.assertEqual(failed, [], f"Import lỗi/chu trình: {failed}")

    def test_tran_import_trong_ham(self):
        total = 0
        per_file: dict[str, int] = {}
        for path in _py_files():
            tree = _parse(path)
            n = 0
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    n += sum(isinstance(s, (ast.Import, ast.ImportFrom)) for s in ast.walk(node))
            if n:
                per_file[str(path.relative_to(ROOT))] = n
                total += n
        self.assertLessEqual(
            total,
            MAX_IN_FUNCTION_IMPORTS,
            f"Import trong hàm tăng lên {total} (trần {MAX_IN_FUNCTION_IMPORTS}). Top: "
            + str(sorted(per_file.items(), key=lambda kv: -kv[1])[:3]),
        )


if __name__ == "__main__":
    unittest.main()
