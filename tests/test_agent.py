"""Tests for devjarvo.agent, devjarvo.config, and devjarvo.cli."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from devjarvo.agent import MaxStepsExceeded, run_agent
from devjarvo.cli import main as cli_main
from devjarvo.config import Config, load_config
from devjarvo.llm import AssistantMessage, ToolCall
from devjarvo.tools import ToolRegistry


class _FakeLLM:
    def __init__(self, responses: list[AssistantMessage]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict]] = []

    def chat(self, messages, tools=None):
        self.calls.append([dict(m) for m in messages])
        return self._responses.pop(0)


class TestAgentAndCLI(unittest.TestCase):
    def test_agent_executes_tools_and_finishes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "hello.py"
            target.write_text("VALUE = 1\n", encoding="utf-8")

            fake_llm = _FakeLLM(
                [
                    AssistantMessage(
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="call_read",
                                name="read_file",
                                arguments_json=json.dumps({"path": "hello.py"}),
                            )
                        ],
                    ),
                    AssistantMessage(
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="call_edit",
                                name="edit_file",
                                arguments_json=json.dumps(
                                    {
                                        "path": "hello.py",
                                        "old_text": "VALUE = 1",
                                        "new_text": "VALUE = 42",
                                    }
                                ),
                            )
                        ],
                    ),
                    AssistantMessage(
                        content="Updated VALUE to 42 in hello.py.",
                        usage={"total_tokens": 100},
                    ),
                ]
            )
            statuses: list[str] = []
            cfg = Config(
                api_key="test",
                base_url="http://localhost:11434/v1",
                model="test-model",
                repo_root=root,
                max_steps=5,
                verbose=True,
            )
            registry = ToolRegistry(root, output_fn=lambda _msg: None)
            result = run_agent(
                "Change VALUE to 42",
                cfg,
                client=fake_llm,
                registry=registry,
                status_fn=statuses.append,
            )

            self.assertEqual(result, "Updated VALUE to 42 in hello.py.")
            self.assertEqual(target.read_text(encoding="utf-8"), "VALUE = 42\n")
            self.assertEqual(len(fake_llm.calls), 3)
            self.assertIn("hello.py", fake_llm.calls[0][1]["content"])
            self.assertTrue(any("100 tokens" in s for s in statuses))

    def test_load_config_local_allows_missing_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    load_config(cwd=tmp)

                local_cfg = load_config(
                    cwd=tmp,
                    base_url="http://localhost:11434/v1",
                    model="qwen2.5-coder",
                )
                self.assertEqual(local_cfg.api_key, "local-no-key")
                self.assertEqual(local_cfg.model, "qwen2.5-coder")

    def test_cli_returns_error_when_api_key_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {}, clear=True):
                code = cli_main(["--cwd", tmp, "fix bug"])
                self.assertEqual(code, 1)

    def test_agent_raises_when_max_steps_exhausted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hello.py").write_text("VALUE = 1\n", encoding="utf-8")
            fake_llm = _FakeLLM(
                [
                    AssistantMessage(
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="call_read",
                                name="read_file",
                                arguments_json=json.dumps({"path": "hello.py"}),
                            )
                        ],
                    )
                ]
            )
            cfg = Config(
                api_key="test",
                base_url="http://127.0.0.1:9/v1",
                model="test-model",
                repo_root=root,
                max_steps=1,
            )
            with self.assertRaises(MaxStepsExceeded) as ctx:
                run_agent(
                    "Read hello.py",
                    cfg,
                    client=fake_llm,
                    registry=ToolRegistry(root, output_fn=lambda _msg: None),
                    status_fn=lambda _msg: None,
                )
            self.assertIn("max_steps (1)", str(ctx.exception))

    def test_cli_returns_error_when_max_steps_exhausted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {}, clear=True):
                with patch("devjarvo.cli.run_agent", side_effect=MaxStepsExceeded(3)):
                    code = cli_main(
                        ["--base-url", "http://127.0.0.1:9/v1", "--cwd", tmp, "do thing"]
                    )
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
