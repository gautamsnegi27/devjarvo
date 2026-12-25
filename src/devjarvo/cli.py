"""Single-shot CLI entrypoint for devjarvo."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from devjarvo import __version__
from devjarvo.agent import MaxStepsExceeded, run_agent
from devjarvo.config import load_config
from devjarvo.llm import LLMError


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="devjarvo",
        description="Fast, compact single-shot CLI coding agent.",
    )
    parser.add_argument(
        "prompt",
        nargs="*",
        help="Coding task prompt (or pipe prompt via stdin).",
    )
    parser.add_argument(
        "-m",
        "--model",
        help="Model name (overrides DEVJARVO_MODEL / OPENAI_MODEL).",
    )
    parser.add_argument(
        "--base-url",
        help="OpenAI-compatible base URL (overrides OPENAI_BASE_URL).",
    )
    parser.add_argument(
        "--cwd",
        help="Target repository directory (default: current directory).",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        help="Maximum agent tool steps (default: 20).",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Auto-approve shell commands without prompting.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show full tool arguments and token usage.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def _resolve_prompt(prompt_parts: list[str]) -> str:
    if prompt_parts:
        return " ".join(prompt_parts).strip()
    if not sys.stdin.isatty():
        return sys.stdin.read().strip()
    return ""


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    prompt = _resolve_prompt(args.prompt)
    if not prompt:
        parser.print_help(sys.stderr)
        return 2

    try:
        config = load_config(
            model=args.model,
            base_url=args.base_url,
            cwd=args.cwd,
            max_steps=args.max_steps,
            auto_approve_commands=args.yes,
            verbose=args.verbose,
        )
        result = run_agent(prompt, config)
    except (ValueError, LLMError, MaxStepsExceeded) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nAborted.", file=sys.stderr)
        return 130

    if result:
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
