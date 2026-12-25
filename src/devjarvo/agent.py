"""Core single-shot coding agent loop."""

from __future__ import annotations

import json
import sys
from typing import Any, Callable

from devjarvo.config import Config
from devjarvo.llm import OpenAICompatClient
from devjarvo.repo import build_repo_map
from devjarvo.tools import ToolRegistry


class MaxStepsExceeded(RuntimeError):
    """Raised when every agent step is spent on tool calls."""

    def __init__(self, max_steps: int) -> None:
        self.max_steps = max_steps
        super().__init__(
            f"Stopped after reaching max_steps ({max_steps}) without a final answer."
        )


SYSTEM_PROMPT = """\
You are devjarvo, a fast, compact CLI coding agent.
Your sole job is to understand the repository and implement the requested code changes cleanly.

Rules:
- Inspect relevant files with search_text and read_file before editing.
- Make minimal, accurate edits with edit_file or write_file matching existing style.
- Do not fabricate file contents, symbols, or command results.
- Only call run_command when running tests, builds, or linters is necessary to verify changes (the user is asked before execution).
- Keep final output concise: list files changed and key verification results."""


def _summarize_args(raw_args: str, verbose: bool) -> str:
    if verbose:
        return raw_args
    try:
        parsed = json.loads(raw_args) if raw_args else {}
    except json.JSONDecodeError:
        return raw_args[:60]
    if not isinstance(parsed, dict):
        return str(parsed)[:60]
    parts: list[str] = []
    for key, value in parsed.items():
        if key in {"content", "new_text", "old_text"}:
            parts.append(f"{key}=<{len(str(value))} chars>")
        else:
            parts.append(f"{key}={value!r}")
    summary = ", ".join(parts)
    return summary if len(summary) <= 90 else f"{summary[:87]}..."


def run_agent(
    prompt: str,
    config: Config,
    *,
    client: OpenAICompatClient | None = None,
    registry: ToolRegistry | None = None,
    status_fn: Callable[[str], None] | None = None,
) -> str:
    """Run the coding agent until it answers, or raise MaxStepsExceeded."""
    llm = client or OpenAICompatClient(
        base_url=config.base_url,
        api_key=config.api_key,
        model=config.model,
        timeout_seconds=config.timeout_seconds,
    )
    tools = registry or ToolRegistry(
        config.repo_root,
        auto_approve_commands=config.auto_approve_commands,
    )
    emit_status = status_fn or (lambda msg: print(msg, file=sys.stderr))

    repo_map = build_repo_map(config.repo_root)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"Task:\n{prompt}\n\nRepository files:\n{repo_map}",
        },
    ]

    total_tokens = 0
    tool_schemas = tools.schemas()

    for step in range(1, config.max_steps + 1):
        reply = llm.chat(messages, tools=tool_schemas)
        total_tokens += reply.usage.get("total_tokens", 0)

        if not reply.tool_calls:
            if config.verbose and total_tokens:
                emit_status(f"[done in {step} step(s), {total_tokens} tokens]")
            return reply.content.strip()

        messages.append(
            {
                "role": "assistant",
                "content": reply.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": tc.arguments_json,
                        },
                        **tc.extra,
                    }
                    for tc in reply.tool_calls
                ],
            }
        )

        for tc in reply.tool_calls:
            arg_summary = _summarize_args(tc.arguments_json, config.verbose)
            emit_status(f"[{step}/{config.max_steps}] {tc.name}({arg_summary})")
            result = tools.execute(tc.name, tc.arguments_json)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                }
            )

    raise MaxStepsExceeded(config.max_steps)
