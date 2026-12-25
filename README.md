# devjarvo

Fast, compact, zero-dependency Python 3.12 single-shot CLI coding agent.

## Features
- **Instant startup**: Pure Python standard library (`urllib.request`, `json`, `difflib`, `argparse`, `subprocess`).
- **Immediate repo awareness**: Indexes repository files (via `git ls-files` with directory-walk fallback) on startup.
- **Focused coding tools**: `list_files`, `search_text`, `read_file`, `edit_file`, `write_file`, and confirmation-gated `run_command`.
- **Works with any OpenAI-compatible API**: OpenAI, OpenRouter, Gemini's OpenAI endpoint, or local Ollama.

## Installation

```powershell
python -m pip install -e .
```

## Configuration

Set your API key and optional endpoint/model defaults:

```powershell
$env:OPENAI_API_KEY = "your-api-key"
$env:OPENAI_BASE_URL = "https://api.openai.com/v1"   # optional
$env:DEVJARVO_MODEL = "gpt-4o-mini"                  # optional
```

For local Ollama (no API key needed):

```powershell
devjarvo --base-url http://localhost:11434/v1 --model qwen2.5-coder:14b "fix the bug in parser.py"
```

## Usage

Run inside any project directory:

```powershell
devjarvo "add input validation to parse_args and update tests"
```

### Options
- `-m, --model`: Override model name
- `--base-url`: Override OpenAI-compatible base URL
- `--cwd`: Target repository directory (defaults to current working directory)
- `--max-steps`: Maximum agent loop iterations (default `20`)
- `-y, --yes`: Auto-approve shell commands without `[y/N]` confirmation
- `-v, --verbose`: Print full tool arguments and token usage

## Running Tests

```powershell
python -m unittest discover -s tests -v
```

## Folder structure

`devjarvo` is a src-layout Python package. Source lives under `src/devjarvo/`, tests sit beside it, and packaging is defined at the repo root. There is no app framework or extra runtime dependency.

```text
devjarvo/
├── pyproject.toml          # package metadata and the `devjarvo` console script
├── README.md
├── IMPLEMENTATION_PLAN.md  # design notes for each module
├── src/
│   └── devjarvo/           # the installable package
│       ├── __init__.py     # package docstring and version
│       ├── __main__.py     # `python -m devjarvo` entry
│       ├── cli.py          # flags, prompt, and main()
│       ├── config.py       # env vars and flags → Config
│       ├── agent.py        # tool-calling loop
│       ├── llm.py          # OpenAI-compatible HTTP client
│       ├── repo.py         # git-aware file map
│       └── tools.py        # read, search, edit, write, gated shell
└── tests/
    ├── test_repo.py
    ├── test_tools.py
    ├── test_llm.py
    └── test_agent.py
```

`__pycache__` and `src/devjarvo.egg-info` appear after tests and `pip install -e .`. They are generated, not source.

A run moves through the package in this order:

1. `pyproject.toml` registers `devjarvo = "devjarvo.cli:main"`. `python -m devjarvo` goes through `__main__.py`, which calls the same `main`.
2. `cli.py` parses flags and the prompt (arguments or stdin).
3. `config.py` turns those flags and `OPENAI_API_KEY`, `OPENAI_BASE_URL`, and `DEVJARVO_MODEL` into a `Config`.
4. `agent.py` builds the system prompt, asks the model, runs tool calls, and prints the final answer.
5. `repo.py` supplies the first context: a file list from `git ls-files`, or a directory walk if git is unavailable, capped at 250 paths.
6. `llm.py` POSTs to an OpenAI-compatible `/chat/completions` endpoint using `urllib.request`.
7. `tools.py` exposes `list_files`, `search_text`, `read_file`, `edit_file`, `write_file`, and `run_command`. Paths stay inside the repo root, and shell commands ask for `[y/N]` unless `--yes` is set.

The repository the agent edits is the directory you run from, or the path passed to `--cwd`. It is not this package tree.

| Test file | What it covers |
|---|---|
| `test_repo.py` | File discovery and the repo map |
| `test_tools.py` | Path containment, reads, edits, writes, command gating |
| `test_llm.py` | Request shape, retries, tool-call parsing |
| `test_agent.py` | The agent loop, plus config and CLI behavior |
