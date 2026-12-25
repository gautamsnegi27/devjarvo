"""Tests for devjarvo.repo."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from devjarvo.repo import build_repo_map, list_repo_files


class TestRepoMap(unittest.TestCase):
    def test_ignores_common_build_and_venv_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
            (root / "node_modules" / "pkg").mkdir(parents=True)
            (root / "node_modules" / "pkg" / "index.js").write_text("", encoding="utf-8")
            (root / "__pycache__").mkdir()
            (root / "__pycache__" / "app.cpython-312.pyc").write_bytes(b"\x00")
            (root / ".venv").mkdir()
            (root / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")

            files = list_repo_files(root)
            self.assertEqual(files, ["src/app.py"])

    def test_build_repo_map_empty_and_truncated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(build_repo_map(root), "(empty repository)")

            for i in range(5):
                (root / f"file_{i}.txt").write_text("x", encoding="utf-8")

            repo_map = build_repo_map(root, max_files=3)
            lines = repo_map.splitlines()
            self.assertEqual(len(lines), 4)
            self.assertEqual(lines[-1], "... (2 more files omitted)")


if __name__ == "__main__":
    unittest.main()
