"""Runtime configuration for devjarvo."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_MAX_STEPS = 20
DEFAULT_TIMEOUT_SECONDS = 90


@dataclass(frozen=True, slots=True)
class Config:
    """Resolved runtime settings for an agent invocation."""

    api_key: str
    base_url: str
    model: str
    repo_root: Path
    max_steps: int = DEFAULT_MAX_STEPS
    auto_approve_commands: bool = False
    verbose: bool = False
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS


def _is_local_endpoint(base_url: str) -> bool:
    """Return True if base_url points to a local loopback endpoint."""
    host = (urlparse(base_url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"}


def load_config(
    *,
    model: str | None = None,
    base_url: str | None = None,
    cwd: str | Path | None = None,
    max_steps: int | None = None,
    auto_approve_commands: bool = False,
    verbose: bool = False,
) -> Config:
    """Resolve configuration from CLI overrides and environment variables."""
    resolved_base_url = (
        base_url
        or os.environ.get("OPENAI_BASE_URL")
        or DEFAULT_BASE_URL
    ).strip().rstrip("/")

    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        if _is_local_endpoint(resolved_base_url):
            api_key = "local-no-key"
        else:
            raise ValueError(
                "OPENAI_API_KEY is not set. Set OPENAI_API_KEY or pass a local --base-url."
            )

    resolved_model = (
        model
        or os.environ.get("DEVJARVO_MODEL")
        or os.environ.get("OPENAI_MODEL")
        or DEFAULT_MODEL
    ).strip()

    resolved_root = Path(cwd).expanduser().resolve() if cwd else Path.cwd().resolve()
    if not resolved_root.is_dir():
        raise ValueError(f"Working directory does not exist: {resolved_root}")

    resolved_steps = DEFAULT_MAX_STEPS if max_steps is None else max_steps
    if resolved_steps < 1:
        raise ValueError("max_steps must be at least 1.")

    return Config(
        api_key=api_key,
        base_url=resolved_base_url,
        model=resolved_model,
        repo_root=resolved_root,
        max_steps=resolved_steps,
        auto_approve_commands=auto_approve_commands,
        verbose=verbose,
    )
