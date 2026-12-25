"""Tests for devjarvo.llm."""

from __future__ import annotations

import io
import json
import unittest
import urllib.error
from email.message import Message
from unittest.mock import patch

from devjarvo.llm import LLMError, OpenAICompatClient


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class TestOpenAICompatClient(unittest.TestCase):
    def test_chat_parses_tool_calls_and_usage(self) -> None:
        client = OpenAICompatClient(
            base_url="http://localhost:11434/v1/",
            api_key="test-key",
            model="qwen2.5-coder",
        )
        fake_payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "read_file",
                                    "arguments": '{"path": "app.py"}',
                                },
                                "extra_content": {"google": {"thought_signature": "sig_1"}},
                            }
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

        captured_req = {}

        def fake_urlopen(req, timeout=0):
            captured_req["url"] = req.full_url
            captured_req["auth"] = req.get_header("Authorization")
            captured_req["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResponse(fake_payload)

        with patch("devjarvo.llm.urllib.request.urlopen", side_effect=fake_urlopen):
            reply = client.chat(
                [{"role": "user", "content": "hi"}],
                tools=[{"type": "function", "function": {"name": "read_file"}}],
            )

        self.assertEqual(captured_req["url"], "http://localhost:11434/v1/chat/completions")
        self.assertEqual(captured_req["auth"], "Bearer test-key")
        self.assertEqual(captured_req["body"]["tool_choice"], "auto")
        self.assertEqual(len(reply.tool_calls), 1)
        self.assertEqual(reply.tool_calls[0].name, "read_file")
        self.assertEqual(
            reply.tool_calls[0].extra,
            {"extra_content": {"google": {"thought_signature": "sig_1"}}},
        )
        self.assertEqual(reply.usage["total_tokens"], 15)

    def test_retries_on_429_then_succeeds(self) -> None:
        client = OpenAICompatClient(
            base_url="https://api.openai.com/v1",
            api_key="k",
            model="gpt-4o-mini",
            max_retries=1,
        )
        headers = Message()
        headers["Retry-After"] = "0.1"
        err_429 = urllib.error.HTTPError(
            url="https://api.openai.com/v1/chat/completions",
            code=429,
            msg="Too Many Requests",
            hdrs=headers,
            fp=io.BytesIO(b"rate limited"),
        )
        ok_resp = _FakeResponse({"choices": [{"message": {"content": "done"}}]})

        with (
            patch("devjarvo.llm.time.sleep") as mock_sleep,
            patch(
                "devjarvo.llm.urllib.request.urlopen",
                side_effect=[err_429, ok_resp],
            ),
        ):
            reply = client.chat([{"role": "user", "content": "hello"}])

        mock_sleep.assert_called_once()
        self.assertEqual(reply.content, "done")

    def test_non_retryable_http_error_raises_llm_error(self) -> None:
        client = OpenAICompatClient(
            base_url="https://api.openai.com/v1",
            api_key="bad",
            model="gpt-4o-mini",
        )
        err_401 = urllib.error.HTTPError(
            url="https://api.openai.com/v1/chat/completions",
            code=401,
            msg="Unauthorized",
            hdrs=Message(),
            fp=io.BytesIO(b"invalid api key"),
        )
        with patch("devjarvo.llm.urllib.request.urlopen", side_effect=err_401):
            with self.assertRaises(LLMError) as ctx:
                client.chat([{"role": "user", "content": "hello"}])
        self.assertIn("HTTP 401", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
