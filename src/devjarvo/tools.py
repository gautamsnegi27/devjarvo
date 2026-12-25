"""Minimal, repo-scoped coding tools for devjarvo."""

from __future__ import annotations

import difflib
import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from devjarvo.repo import IGNORED_DIRS, is_git_repo, list_repo_files

MAX_TOOL_OUTPUT_CHARS = 12_000
MAX_READ_LINES = 400
MAX_SEARCH_MATCHES = 60
MAX_FILE_BYTES = 1_048_576
COMMAND_TIMEOUT_SECONDS = 60


def _truncate(text: str, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return f"{text[:limit]}\n... ({omitted} chars truncated)"


def _atomic_write_text(target: Path, content: str) -> None:
    """Write text via a same-directory temp file so a crash cannot truncate the target."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".devjarvo.tmp",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _size_error(path: str) -> str:
    return f"Error: file exceeds {MAX_FILE_BYTES} byte limit: {path}"


def _default_output(message: str) -> None:
    print(message, file=sys.stderr)


def _default_confirm(command: str) -> bool:
    if not sys.stdin.isatty():
        return False
    print(f"\nRun shell command: {command}", file=sys.stderr)
    try:
        answer = input("Allow? [y/N]: ").strip().lower()
    except EOFError:
        return False
    return answer in {"y", "yes"}


class ToolRegistry:
    """Executes repo-scoped coding tools and exposes OpenAI function schemas."""

    def __init__(
        self,
        repo_root: Path,
        *,
        auto_approve_commands: bool = False,
        confirm_fn: Callable[[str], bool] | None = None,
        output_fn: Callable[[str], None] | None = None,
    ) -> None:
        self.repo_root = repo_root.resolve()
        self.auto_approve_commands = auto_approve_commands
        self._confirm = confirm_fn or _default_confirm
        self._output = output_fn or _default_output
        self._use_git_grep = is_git_repo(self.repo_root)

    def schemas(self) -> list[dict[str, Any]]:
        """Return OpenAI-compatible function tool definitions."""
        return [
            {
                "type": "function",
                "function": {
                    "name": "list_files",
                    "description": "List files and directories under a relative path.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Relative directory path (default '.').",
                            },
                            "max_depth": {
                                "type": "integer",
                                "description": "Maximum traversal depth (default 3).",
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_text",
                    "description": "Search repository files for a regex or literal text pattern.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "pattern": {
                                "type": "string",
                                "description": "Regular expression pattern to search for.",
                            },
                            "path": {
                                "type": "string",
                                "description": "Relative directory or file path (default '.').",
                            },
                            "file_glob": {
                                "type": "string",
                                "description": "Optional filename glob filter, e.g. '*.py'.",
                            },
                        },
                        "required": ["pattern"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a line-numbered range from a file in the repository.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Relative path to the file.",
                            },
                            "start_line": {
                                "type": "integer",
                                "description": "1-based start line (default 1).",
                            },
                            "end_line": {
                                "type": "integer",
                                "description": "1-based inclusive end line (default 200).",
                            },
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "edit_file",
                    "description": "Replace exact text inside an existing file.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Relative path to the file.",
                            },
                            "old_text": {
                                "type": "string",
                                "description": "Exact text to replace.",
                            },
                            "new_text": {
                                "type": "string",
                                "description": "Replacement text.",
                            },
                            "replace_all": {
                                "type": "boolean",
                                "description": "Replace all occurrences instead of requiring uniqueness.",
                            },
                        },
                        "required": ["path", "old_text", "new_text"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "write_file",
                    "description": "Create a new file or overwrite an existing file.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Relative path to the file.",
                            },
                            "content": {
                                "type": "string",
                                "description": "Full file contents to write.",
                            },
                        },
                        "required": ["path", "content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "run_command",
                    "description": "Run a shell command in the repository after asking the user for confirmation.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {
                                "type": "string",
                                "description": "Shell command to execute (e.g. 'pytest -q').",
                            },
                        },
                        "required": ["command"],
                    },
                },
            },
        ]

    def execute(self, name: str, raw_arguments: str | dict[str, Any]) -> str:
        """Dispatch a tool call by name and return a bounded string result."""
        if isinstance(raw_arguments, str):
            try:
                args = json.loads(raw_arguments) if raw_arguments.strip() else {}
            except json.JSONDecodeError as exc:
                return f"Error: invalid JSON arguments for {name}: {exc}"
        else:
            args = raw_arguments

        if not isinstance(args, dict):
            return f"Error: arguments for {name} must be a JSON object."

        handlers: dict[str, Callable[..., str]] = {
            "list_files": self.list_files,
            "search_text": self.search_text,
            "read_file": self.read_file,
            "edit_file": self.edit_file,
            "write_file": self.write_file,
            "run_command": self.run_command,
        }
        handler = handlers.get(name)
        if handler is None:
            return f"Error: unknown tool '{name}'."

        try:
            return _truncate(handler(**args))
        except TypeError as exc:
            return f"Error: invalid parameters for {name}: {exc}"
        except ValueError as exc:
            return f"Error: {exc}"
        except OSError as exc:
            return f"Error: filesystem failure in {name}: {exc}"

    def _resolve_safe_path(self, rel_path: str) -> Path:
        if not rel_path or not isinstance(rel_path, str):
            raise ValueError("Path must be a non-empty string.")
        candidate = Path(rel_path)
        if candidate.is_absolute():
            resolved = candidate.resolve()
        else:
            resolved = (self.repo_root / candidate).resolve()
        if resolved != self.repo_root and not resolved.is_relative_to(self.repo_root):
            raise ValueError(f"Path escapes repository root: {rel_path}")
        rel_parts = () if resolved == self.repo_root else resolved.relative_to(self.repo_root).parts
        if any(part.lower() == ".git" for part in rel_parts):
            raise ValueError(f"Refusing to access .git path: {rel_path}")
        return resolved

    def _rel_posix(self, target: Path) -> str:
        rel = target.relative_to(self.repo_root).as_posix()
        return "." if rel == "." else rel

    def list_files(self, path: str = ".", max_depth: int = 3) -> str:
        """List files and directories under path up to max_depth."""
        target = self._resolve_safe_path(path)
        if not target.exists():
            return f"Error: path does not exist: {path}"
        if target.is_file():
            return self._rel_posix(target)

        depth_limit = max(1, min(int(max_depth), 8))
        entries: list[str] = []
        base_parts = len(target.parts)

        for dirpath, dirnames, filenames in os.walk(target):
            current = Path(dirpath)
            depth = len(current.parts) - base_parts
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in IGNORED_DIRS and not d.endswith(".egg-info")
            )
            if depth >= depth_limit:
                dirnames[:] = []

            for d in dirnames:
                entries.append(f"{(current / d).relative_to(self.repo_root).as_posix()}/")
            for f in sorted(filenames):
                entries.append((current / f).relative_to(self.repo_root).as_posix())

            if len(entries) >= 200:
                entries = entries[:200]
                entries.append("... (listing truncated at 200 entries)")
                break

        return "\n".join(entries) if entries else "(empty directory)"

    def search_text(
        self,
        pattern: str,
        path: str = ".",
        file_glob: str | None = None,
    ) -> str:
        """Search files for a regex pattern and return matching lines."""
        if not pattern:
            raise ValueError("pattern must be non-empty.")

        target = self._resolve_safe_path(path)
        if not target.exists():
            return f"Error: path does not exist: {path}"

        if self._use_git_grep and file_glob is None:
            git_result = self._search_via_git_grep(pattern, target)
            if git_result is not None:
                return git_result

        return self._search_via_python(pattern, target, file_glob)

    def _search_via_git_grep(self, pattern: str, target: Path) -> str | None:
        rel_target = self._rel_posix(target)
        cmd = [
            "git",
            "-C",
            str(self.repo_root),
            "-c",
            "color.ui=never",
            "grep",
            "-n",
            "-I",
            "-E",
            "--untracked",
            "-e",
            pattern,
            "--",
        ]
        if rel_target != ".":
            cmd.append(rel_target)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None

        if proc.returncode == 1:
            return "No matches found."
        if proc.returncode != 0:
            return None

        lines = proc.stdout.splitlines()
        if len(lines) > MAX_SEARCH_MATCHES:
            shown = lines[:MAX_SEARCH_MATCHES]
            shown.append(f"... ({len(lines) - MAX_SEARCH_MATCHES} more matches omitted)")
            return "\n".join(shown)
        return "\n".join(lines) if lines else "No matches found."

    def _search_via_python(
        self,
        pattern: str,
        target: Path,
        file_glob: str | None,
    ) -> str:
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"Invalid regex '{pattern}': {exc}") from exc

        if target.is_file():
            candidates = [self._rel_posix(target)]
        else:
            rel_prefix = self._rel_posix(target)
            all_files = list_repo_files(self.repo_root)
            if rel_prefix == ".":
                candidates = all_files
            else:
                prefix = f"{rel_prefix}/"
                candidates = [f for f in all_files if f == rel_prefix or f.startswith(prefix)]

        matches: list[str] = []
        skipped = 0
        for rel_file in candidates:
            if file_glob and not fnmatch.fnmatch(Path(rel_file).name, file_glob):
                continue
            full_path = self.repo_root / rel_file
            try:
                if full_path.stat().st_size > MAX_FILE_BYTES:
                    skipped += 1
                    continue
                sample = full_path.read_bytes()[:4096]
                if b"\x00" in sample:
                    continue
                text = full_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue

            for lineno, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    matches.append(f"{rel_file}:{lineno}: {line[:240]}")
                    if len(matches) >= MAX_SEARCH_MATCHES:
                        matches.append("... (match limit reached)")
                        return "\n".join(matches)

        if not matches:
            result = "No matches found."
        else:
            result = "\n".join(matches)
        if skipped:
            result += f"\n... (skipped {skipped} file(s) over {MAX_FILE_BYTES} bytes)"
        return result

    def read_file(
        self,
        path: str,
        start_line: int = 1,
        end_line: int = 200,
    ) -> str:
        """Read 1-based inclusive line range from a repository file."""
        target = self._resolve_safe_path(path)
        if not target.exists():
            return f"Error: file does not exist: {path}"
        if not target.is_file():
            return f"Error: path is not a file: {path}"
        if target.stat().st_size > MAX_FILE_BYTES:
            return _size_error(path)

        raw = target.read_bytes()
        if b"\x00" in raw[:4096]:
            return f"Binary file cannot be displayed as text: {path}"
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return f"Error: file is not valid UTF-8: {path}"

        lines = text.splitlines()
        total = len(lines)
        if total == 0:
            return f"{path} (empty file)"

        start = max(1, int(start_line))
        end = max(start, int(end_line))
        if end - start + 1 > MAX_READ_LINES:
            end = start + MAX_READ_LINES - 1
        end = min(end, total)

        if start > total:
            return f"Error: start_line {start} exceeds file length ({total} lines)."

        formatted = [
            f"{idx:>4} | {lines[idx - 1]}"
            for idx in range(start, end + 1)
        ]
        if end < total:
            formatted.append(f"... (showing lines {start}-{end} of {total})")
        return "\n".join(formatted)

    def edit_file(
        self,
        path: str,
        old_text: str,
        new_text: str,
        replace_all: bool = False,
    ) -> str:
        """Replace exact text inside an existing file and emit a unified diff."""
        target = self._resolve_safe_path(path)
        if not target.is_file():
            return f"Error: file does not exist: {path}"
        if old_text == "":
            raise ValueError("old_text must be non-empty; use write_file to create/overwrite.")
        if target.stat().st_size > MAX_FILE_BYTES:
            return _size_error(path)

        raw = target.read_bytes()
        if b"\x00" in raw[:4096]:
            return f"Error: cannot edit binary file: {path}"
        try:
            original = raw.decode("utf-8")
        except UnicodeDecodeError:
            return f"Error: file is not valid UTF-8: {path}"

        use_crlf = "\r\n" in original
        working = original.replace("\r\n", "\n") if use_crlf else original
        old_norm = old_text.replace("\r\n", "\n")
        new_norm = new_text.replace("\r\n", "\n")

        count = working.count(old_norm)
        if count == 0:
            return f"Error: old_text not found in {path}."
        if count > 1 and not replace_all:
            return (
                f"Error: old_text matched {count} times in {path}; "
                "include more context or set replace_all=true."
            )

        updated_working = (
            working.replace(old_norm, new_norm)
            if replace_all
            else working.replace(old_norm, new_norm, 1)
        )
        updated = updated_working.replace("\n", "\r\n") if use_crlf else updated_working
        _atomic_write_text(target, updated)

        rel = self._rel_posix(target)
        self._emit_diff(rel, original, updated)
        applied = count if replace_all else 1
        return f"Edited {rel} ({applied} replacement(s))."

    def write_file(self, path: str, content: str) -> str:
        """Create or overwrite a repository file and emit a unified diff."""
        target = self._resolve_safe_path(path)
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            return f"Error: content exceeds {MAX_FILE_BYTES} byte limit: {path}"

        existed = target.exists()
        previous = ""
        show_diff = True
        if existed:
            if not target.is_file():
                return f"Error: target exists and is not a file: {path}"
            if target.stat().st_size > MAX_FILE_BYTES:
                show_diff = False
            else:
                raw_prev = target.read_bytes()
                if b"\x00" in raw_prev[:4096]:
                    show_diff = False
                else:
                    try:
                        previous = raw_prev.decode("utf-8")
                    except UnicodeDecodeError:
                        show_diff = False

        _atomic_write_text(target, content)

        rel = self._rel_posix(target)
        if show_diff:
            self._emit_diff(rel, previous, content)
        else:
            self._output(f"Replaced non-text or oversized file {rel}")
        line_count = len(content.splitlines())
        verb = "Updated" if existed else "Created"
        return f"{verb} {rel} ({line_count} lines)."

    def run_command(self, command: str) -> str:
        """Execute a shell command in repo_root after user confirmation."""
        if not command or not command.strip():
            raise ValueError("command must be non-empty.")

        approved = self.auto_approve_commands or self._confirm(command)
        if not approved:
            return "Command execution denied by user."

        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=self.repo_root,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=COMMAND_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return f"Command timed out after {COMMAND_TIMEOUT_SECONDS}s."

        parts = [f"Exit code: {proc.returncode}"]
        if proc.stdout.strip():
            parts.append(f"STDOUT:\n{proc.stdout.rstrip()}")
        if proc.stderr.strip():
            parts.append(f"STDERR:\n{proc.stderr.rstrip()}")
        return "\n".join(parts)

    def _emit_diff(self, rel_path: str, before: str, after: str) -> None:
        diff_lines = list(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=f"a/{rel_path}",
                tofile=f"b/{rel_path}",
                n=2,
            )
        )
        if not diff_lines:
            return
        max_lines = 80
        rendered = "".join(diff_lines[:max_lines]).rstrip()
        if len(diff_lines) > max_lines:
            rendered += f"\n... ({len(diff_lines) - max_lines} more diff lines)"
        self._output(rendered)
