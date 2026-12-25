# Implementation Plan: `devjarvo` Compact CLI Coding Agent

## Goal Description
Build `devjarvo`, a fast, compact, single-shot CLI coding agent in Python 3.12 that understands a repository quickly and writes/edits code for a given prompt using an OpenAI-compatible `/chat/completions` API, with explicit user confirmation before executing shell commands.

Key design principles:
- **Fast startup & zero runtime bloat**: Pure Python 3.12 standard library (`urllib.request`, `json`, `argparse`, `difflib`, `subprocess`, `pathlib`), avoiding heavy frameworks or slow imports.
- **Immediate repo comprehension**: Injects a compact, ignore-aware repo file map into the initial context (using `git ls-files` when available) to eliminate wasted discovery turns.
- **Focused toolset**: Only the minimum tools needed to understand code, edit files, and optionally run verification commands after asking the user.
- **Single-shot ergonomics**: Invoke directly as `devjarvo "implement X"` (or via `python -m devjarvo` / piped stdin) from any project root.

---

## Configuration & Compatibility Notes

- **Zero External Runtime Dependencies**: Uses Python 3.12's standard library (`urllib.request`) for OpenAI-compatible HTTP calls instead of `openai` or `httpx`, keeping startup fast and installation dependency-free.
- **Environment Variables & CLI Flags**:
  - `OPENAI_API_KEY`: Required unless pointing at a local loopback endpoint (`localhost`, `127.0.0.1`, `::1`).
  - `OPENAI_BASE_URL`: Defaults to `https://api.openai.com/v1`; supports OpenRouter, Ollama (`http://localhost:11434/v1`), Groq, and Gemini's OpenAI-compatible endpoint (`https://generativelanguage.googleapis.com/v1beta/openai`).
  - `DEVJARVO_MODEL` / `OPENAI_MODEL` or `--model`: Defaults to `gpt-4o-mini` (for Gemini's OpenAI endpoint, `gemini-3.5-flash-lite` is verified).
  - `--yes` / `-y`: Skip shell command confirmation in trusted scripts (defaults to prompting `[y/N]`).

---

## Architecture Overview

```mermaid
flowchart LR
    CLI["cli.py / __main__.py"] --> Config["config.py (env + flags)"]
    CLI --> Agent["agent.py (tool loop)"]
    Agent --> Repo["repo.py (fast repo map)"]
    Agent --> LLM["llm.py (OpenAI-compatible HTTP)"]
    Agent --> Tools["tools.py (read / search / edit / write / gated cmd)"]
    Tools -->|confirm y/N| Shell["subprocess (tests / builds)"]
```

### Package Layout
```text
devjarvo/
├── IMPLEMENTATION_PLAN.md
├── pyproject.toml
├── README.md
├── src/
│   └── devjarvo/
│       ├── __init__.py
│       ├── __main__.py
│       ├── config.py
│       ├── repo.py
│       ├── llm.py
│       ├── tools.py
│       ├── agent.py
│       └── cli.py
└── tests/
    ├── test_repo.py
    ├── test_tools.py
    ├── test_llm.py
    └── test_agent.py
```

---

## Implemented Components

### Packaging & Entrypoint
- `pyproject.toml`: PEP 621 package definition using `setuptools>=68`, `requires-python = ">=3.12"`, `dependencies = []`, and console script `devjarvo = "devjarvo.cli:main"`.
- `src/devjarvo/__main__.py`: Supports `python -m devjarvo` invocation delegating to `devjarvo.cli:main`.

### Configuration & LLM Client
- `src/devjarvo/config.py`: Resolves `api_key` (allowing `"local-no-key"` for loopback URLs), `base_url` (`--base-url` > `OPENAI_BASE_URL` > `https://api.openai.com/v1`), `model` (`--model` > `DEVJARVO_MODEL` > `OPENAI_MODEL` > `gpt-4o-mini`), `max_steps` (default `20`), `auto_approve_commands` (`--yes`), `repo_root` (`--cwd`), and `timeout_seconds` (`90`).
- `src/devjarvo/llm.py`: `OpenAICompatClient` built on `urllib.request`:
  - POSTs to `{base_url.rstrip('/')}/chat/completions` with `messages`, `tools`, `tool_choice="auto"`, and `temperature=0.1`.
  - Retries `429` / `500` / `502` / `503` / `504`, `URLError`, `TimeoutError`, and `JSONDecodeError` up to 2 times with exponential backoff (honoring numeric `Retry-After`).
  - Preserves extra provider-specific fields on `tool_calls` (such as Gemini 3.x `extra_content.google.thought_signature`) inside `ToolCall.extra` for multi-turn round-tripping.

### Repository Mapping & Agent Tools
- `src/devjarvo/repo.py`: Fast file indexing via `git ls-files --cached --others --exclude-standard` with `os.walk` fallback pruning `.git`, `.hg`, `.svn`, `node_modules`, `__pycache__`, `.venv`, `venv`, `dist`, `build`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`, `.tox`, `.eggs`, `target`, and `*.egg-info`, capped at `250` paths.
- `src/devjarvo/tools.py`: `ToolRegistry` enforcing repository-root path containment and `12,000`-char output truncation:
  1. `list_files(path=".", max_depth=3)`: Lists entries up to `max_depth` (clamped 1–8, capped at 200 entries).
  2. `search_text(pattern, path=".", file_glob=None)`: Uses `git grep -n -I -E` when in a Git repo with no `file_glob`, falling back to Python regex scanning, capped at `60` matches.
  3. `read_file(path, start_line=1, end_line=200)`: Line-numbered reads (capped at `400` lines per read) with binary detection.
  4. `edit_file(path, old_text, new_text, replace_all=False)`: Exact replacement with CRLF/LF preservation, uniqueness validation, and unified diff output to `stderr`.
  5. `write_file(path, content)`: Creates parent directories, writes UTF-8 text, and emits a unified diff summary to `stderr`.
  6. `run_command(command)`: Prompts `[y/N]` on `stderr`/`stdin` unless `--yes` is set (denies safely when non-interactive without `--yes`), executing in `repo_root` with a `60s` timeout.

### Agent Loop & CLI
- `src/devjarvo/agent.py`: `run_agent` injects `SYSTEM_PROMPT` and the repo map, iterates up to `max_steps`, forwards `ToolCall.extra` fields back to the model, logs `[step/max_steps] tool(args)` to `stderr`, and prints the final answer to `stdout`.
- `src/devjarvo/cli.py`: Single-shot CLI accepting positional prompt words or piped `stdin`, with `-m/--model`, `--base-url`, `--cwd`, `--max-steps`, `-y/--yes`, `-v/--verbose`, and `--version`.

---

## Verification Results

### Automated Tests
```powershell
python -m pip install -e .
python -m unittest discover -s tests -v
```
- All **15 unit tests** across `tests/test_repo.py`, `tests/test_tools.py`, `tests/test_llm.py`, and `tests/test_agent.py` pass.

### Live Verification
- `devjarvo --help` verified CLI usage and flags.
- Live single-shot run verified against `https://generativelanguage.googleapis.com/v1beta/openai` with `--model gemini-3.5-flash-lite` (2 steps, `read_file` tool call + `thought_signature` round-trip, `2687` tokens).
