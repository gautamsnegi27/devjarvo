"""Fast repository file discovery and map formatting."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

IGNORED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        "dist",
        "build",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".eggs",
        "target",
    }
)


def is_git_repo(root: Path) -> bool:
    """Return True if root is inside a Git work tree."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
        )
        return proc.returncode == 0 and proc.stdout.strip() == "true"
    except (OSError, subprocess.SubprocessError):
        return False


def _is_ignored_relpath(rel_path: str) -> bool:
    """Return True if any path segment is in IGNORED_DIRS."""
    parts = rel_path.replace("\\", "/").split("/")
    return any(part in IGNORED_DIRS or part.endswith(".egg-info") for part in parts[:-1])


def _list_via_git(root: Path) -> list[str] | None:
    """List tracked and non-ignored untracked files via git ls-files."""
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "--cached",
                "--others",
                "--exclude-standard",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if proc.returncode != 0:
        return None

    files = [
        line.strip().replace("\\", "/")
        for line in proc.stdout.splitlines()
        if line.strip() and not _is_ignored_relpath(line.strip())
    ]
    return sorted(set(files))


def _list_via_walk(root: Path) -> list[str]:
    """Fallback directory walk pruning common build and virtualenv folders."""
    results: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in IGNORED_DIRS and not d.endswith(".egg-info")
        )
        rel_dir = Path(dirpath).relative_to(root)
        for name in sorted(filenames):
            rel = (rel_dir / name).as_posix() if rel_dir != Path(".") else name
            results.append(rel)
    return results


def list_repo_files(root: Path) -> list[str]:
    """Return sorted relative POSIX file paths in the repository."""
    if is_git_repo(root):
        git_files = _list_via_git(root)
        if git_files is not None:
            return git_files
    return _list_via_walk(root)


def build_repo_map(root: Path, max_files: int = 250) -> str:
    """Return a compact newline-delimited list of repository files."""
    files = list_repo_files(root)
    if not files:
        return "(empty repository)"

    if len(files) <= max_files:
        return "\n".join(files)

    shown = files[:max_files]
    remaining = len(files) - max_files
    return "\n".join([*shown, f"... ({remaining} more files omitted)"])
