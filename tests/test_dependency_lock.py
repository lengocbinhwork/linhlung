"""Khoá phiên bản dependency: requirements.lock phải đủ hash và khớp requirements.txt."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements.lock"
REQ = ROOT / "requirements.txt"

_PKG_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s\\;]+)")


def _logical_lines(text: str) -> list[str]:
    """Gộp dòng nối bằng dấu ``\\`` của pip-compile thành một dòng logic."""
    merged: list[str] = []
    buf = ""
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.endswith("\\"):
            buf += line[:-1].strip() + " "
            continue
        merged.append((buf + line).strip())
        buf = ""
    if buf:
        merged.append(buf.strip())
    return merged


def _canonical(name: str) -> str:
    """PEP 503: chữ thường, gộp mọi chuỗi [-_.] thành một dấu gạch ngang."""
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def _req_name(spec: str) -> str:
    return _canonical(re.split(r"[<>=!~\[; ]", spec.strip(), maxsplit=1)[0])


class TestDependencyLock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lock_text = LOCK.read_text(encoding="utf-8") if LOCK.is_file() else ""
        cls.lines = _logical_lines(cls.lock_text)

    def test_lock_file_ton_tai(self):
        self.assertTrue(LOCK.is_file(), "Thiếu requirements.lock để cài dependency có xác thực hash")
        self.assertGreater(len(self.lines), 10)

    def test_moi_goi_deu_ghim_version_va_co_hash(self):
        self.assertIn("--hash=sha256:", self.lock_text)
        packages = 0
        for line in self.lines:
            if not line or line.startswith("#") or line.startswith("--"):
                continue
            m = _PKG_RE.match(line)
            self.assertIsNotNone(m, f"Dòng không ghim version: {line[:120]}")
            packages += 1
            self.assertIn("--hash=sha256:", line, f"{m.group(1)} thiếu hash")
        self.assertGreaterEqual(packages, 20)

    def test_khong_dung_vcs_hay_editable(self):
        for line in self.lines:
            self.assertNotIn("-e ", line, "Không cho phép cài editable trong lock")
            self.assertNotIn("git+", line, "Không cho phép cài trực tiếp từ git trong lock")

    def test_moi_dependency_truc_tiep_co_trong_lock(self):
        names = {_canonical(_PKG_RE.match(line).group(1)) for line in self.lines if _PKG_RE.match(line)}
        for spec in REQ.read_text(encoding="utf-8").splitlines():
            spec = spec.strip()
            if not spec or spec.startswith("#"):
                continue
            self.assertIn(_req_name(spec), names, f"{spec} chưa được khoá trong requirements.lock")

    def test_docker_va_ci_dung_lock(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("requirements.lock", dockerfile)
        self.assertIn("--require-hashes", dockerfile)
        ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("--require-hashes", ci)
        self.assertIn("-r requirements.lock", ci)

    def test_lock_pin_discord_py_2_7_1(self):
        # VPS chạy Python 3.12: discord-py 2.4.0 lỗi "no running event loop".
        m = re.search(r"(?m)^discord-py==([0-9.]+)", self.lock_text)
        self.assertIsNotNone(m, "requirements.lock chưa ghim discord-py")
        self.assertTrue(m.group(1).startswith("2.7."), f"discord-py đang ghim {m.group(1)}")

    def test_audioop_lts_co_marker_python_313(self):
        # audioop-lts chỉ có bánh cho Python >= 3.13; thiếu marker sẽ làm 3.12 cài hỏng.
        line = next((ln for ln in self.lines if ln.startswith("audioop-lts==")), "")
        self.assertIn('python_version >= "3.13"', line)


if __name__ == "__main__":
    unittest.main()
