"""Tests for devjarvo.tools."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from devjarvo.tools import ToolRegistry


class TestToolRegistry(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "math_utils.py").write_text(
            "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n",
            encoding="utf-8",
        )
        self.outputs: list[str] = []
        self.registry = ToolRegistry(
            self.root,
            confirm_fn=lambda _cmd: False,
            output_fn=self.outputs.append,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_rejects_path_traversal(self) -> None:
        result = self.registry.execute("read_file", {"path": "../secret.txt"})
        self.assertIn("escapes repository root", result)

        outside = str(self.root.parent / "outside.txt")
        result_abs = self.registry.execute("read_file", {"path": outside})
        self.assertIn("escapes repository root", result_abs)

    def test_list_files_and_search_text(self) -> None:
        listing = self.registry.execute("list_files", {"path": "."})
        self.assertIn("src/", listing)
        self.assertIn("src/math_utils.py", listing)

        matches = self.registry.execute(
            "search_text", {"pattern": r"def (add|sub)", "file_glob": "*.py"}
        )
        self.assertIn("src/math_utils.py:1: def add(a, b):", matches)
        self.assertIn("src/math_utils.py:4: def sub(a, b):", matches)

    def test_read_file_slicing(self) -> None:
        res = self.registry.execute(
            "read_file", {"path": "src/math_utils.py", "start_line": 4, "end_line": 5}
        )
        self.assertIn("   4 | def sub(a, b):", res)
        self.assertIn("   5 |     return a - b", res)
        self.assertNotIn("def add", res)

    def test_edit_file_exact_and_ambiguity_checks(self) -> None:
        ambiguous = self.registry.execute(
            "edit_file",
            {
                "path": "src/math_utils.py",
                "old_text": "return a",
                "new_text": "return int(a)",
            },
        )
        self.assertIn("matched 2 times", ambiguous)

        missing = self.registry.execute(
            "edit_file",
            {
                "path": "src/math_utils.py",
                "old_text": "nonexistent",
                "new_text": "x",
            },
        )
        self.assertIn("not found", missing)

        ok = self.registry.execute(
            "edit_file",
            {
                "path": "src/math_utils.py",
                "old_text": "return a + b",
                "new_text": "return int(a) + int(b)",
            },
        )
        self.assertIn("Edited src/math_utils.py (1 replacement(s)).", ok)
        updated = (self.root / "src" / "math_utils.py").read_text(encoding="utf-8")
        self.assertIn("return int(a) + int(b)", updated)
        self.assertNotIn("\r", updated)
        self.assertTrue(any("-    return a + b" in out for out in self.outputs))
        self.assertEqual(list(self.root.rglob("*.devjarvo.tmp")), [])

    def test_write_file_creates_parents(self) -> None:
        res = self.registry.execute(
            "write_file",
            {"path": "tests/test_math.py", "content": "def test_ok():\n    assert True\n"},
        )
        self.assertEqual(res, "Created tests/test_math.py (2 lines).")
        self.assertTrue((self.root / "tests" / "test_math.py").is_file())
        self.assertEqual(list(self.root.rglob("*.devjarvo.tmp")), [])

    def test_run_command_respects_confirmation(self) -> None:
        denied = self.registry.execute("run_command", {"command": "echo hi"})
        self.assertEqual(denied, "Command execution denied by user.")

        approved_registry = ToolRegistry(
            self.root,
            confirm_fn=lambda _cmd: True,
            output_fn=self.outputs.append,
        )
        with patch("devjarvo.tools.subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = "hello\n"
            mock_run.return_value.stderr = ""
            res = approved_registry.execute("run_command", {"command": "echo hello"})
        self.assertIn("Exit code: 0", res)
        self.assertIn("hello", res)
        self.assertIs(mock_run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_invalid_json_arguments(self) -> None:
        res = self.registry.execute("read_file", "{bad json")
        self.assertIn("invalid JSON arguments", res)

        unknown = self.registry.execute("nope", json.dumps({}))
        self.assertIn("unknown tool", unknown)

    def test_edit_preserves_crlf_without_doubling(self) -> None:
        target = self.root / "crlf.py"
        target.write_bytes(b"def f():\r\n    return 1\r\n")
        result = self.registry.execute(
            "edit_file",
            {
                "path": "crlf.py",
                "old_text": "return 1\r\n",
                "new_text": "return 2\r\n",
            },
        )
        self.assertIn("Edited crlf.py", result)
        self.assertEqual(target.read_bytes(), b"def f():\r\n    return 2\r\n")

    def test_edit_refuses_invalid_utf8(self) -> None:
        target = self.root / "bad.py"
        original = b"value = '\xff'\n"
        target.write_bytes(original)
        result = self.registry.execute(
            "edit_file",
            {"path": "bad.py", "old_text": "value", "new_text": "other"},
        )
        self.assertIn("not valid UTF-8", result)
        self.assertEqual(target.read_bytes(), original)

    def test_refuses_git_metadata_paths(self) -> None:
        result = self.registry.execute(
            "write_file",
            {"path": ".git/hooks/pre-commit", "content": "#!/bin/sh\necho hi\n"},
        )
        self.assertIn("Refusing to access .git path", result)
        self.assertFalse((self.root / ".git" / "hooks" / "pre-commit").exists())

        nested = self.registry.execute(
            "read_file",
            {"path": "src/.git/config"},
        )
        self.assertIn("Refusing to access .git path", nested)

    def test_read_and_write_respect_size_limit(self) -> None:
        target = self.root / "src" / "math_utils.py"
        original = target.read_bytes()
        with patch("devjarvo.tools.MAX_FILE_BYTES", 4):
            read = self.registry.execute("read_file", {"path": "src/math_utils.py"})
            edited = self.registry.execute(
                "edit_file",
                {"path": "src/math_utils.py", "old_text": "def add", "new_text": "def plus"},
            )
            written = self.registry.execute(
                "write_file",
                {"path": "big.py", "content": "hello"},
            )
        self.assertIn("byte limit", read)
        self.assertIn("byte limit", edited)
        self.assertIn("content exceeds", written)
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse((self.root / "big.py").exists())

    def test_git_grep_command_includes_untracked_and_pattern_flag(self) -> None:
        self.registry._use_git_grep = True
        with patch("devjarvo.tools.subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = "src/math_utils.py:1:def add(a, b):\n"
            mock_run.return_value.stderr = ""
            result = self.registry.execute("search_text", {"pattern": "-n"})
        cmd = mock_run.call_args.args[0]
        pattern_at = cmd.index("-e") + 1
        self.assertEqual(cmd[pattern_at], "-n")
        self.assertIn("--untracked", cmd)
        self.assertLess(cmd.index("--untracked"), cmd.index("--"))
        self.assertIn("src/math_utils.py:1:def add(a, b):", result)

    def test_git_grep_finds_untracked_files(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        init = subprocess.run(
            ["git", "init", "-b", "main"],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
        )
        if init.returncode != 0:
            self.skipTest(init.stderr.strip() or "git init failed")
        tracked = self.root / "tracked.py"
        tracked.write_text("TRACKED_NEEDLE\n", encoding="utf-8")
        added = subprocess.run(
            ["git", "add", "tracked.py"],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
        )
        if added.returncode != 0:
            self.skipTest(added.stderr.strip() or "git add failed")
        committed = subprocess.run(
            [
                "git",
                "-c",
                "user.email=devjarvo-test@example.com",
                "-c",
                "user.name=devjarvo",
                "commit",
                "-m",
                "init",
            ],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
        )
        if committed.returncode != 0:
            self.skipTest(committed.stderr.strip() or "git commit failed")

        (self.root / "brand_new.py").write_text("UNTRACKED_NEEDLE\n", encoding="utf-8")
        (self.root / "dash.py").write_text("flag -n stays\n", encoding="utf-8")
        registry = ToolRegistry(
            self.root,
            confirm_fn=lambda _cmd: False,
            output_fn=lambda _msg: None,
        )
        untracked = registry.execute("search_text", {"pattern": "UNTRACKED_NEEDLE"})
        self.assertIn("brand_new.py:1:UNTRACKED_NEEDLE", untracked)
        self.assertNotIn("brand_new.py:1: UNTRACKED_NEEDLE", untracked)

        dashed = registry.execute("search_text", {"pattern": "-n"})
        self.assertIn("dash.py:1:flag -n stays", dashed)
        self.assertNotIn("dash.py:1: flag -n stays", dashed)


if __name__ == "__main__":
    unittest.main()
