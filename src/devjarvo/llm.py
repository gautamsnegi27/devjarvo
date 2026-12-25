"""Compact OpenAI-compatible Chat Completions HTTP client."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any


class LLMError(RuntimeError):
    """Raised when an LLM API call fails permanently."""


@dataclass(frozen=True, slots=True)
class ToolCall:
    """Normalized function tool call returned by the model."""

    id: str
    name: str
    arguments_json: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AssistantMessage:
    """Normalized assistant turn response."""

    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


def _extract_text_content(raw_content: Any) -> str:
    """Normalize string or content-part list responses into plain text."""
    if raw_content is None:
        return ""
    if isinstance(raw_content, str):
        return raw_content
    if isinstance(raw_content, list):
        parts: list[str] = []
        for item in raw_content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    return str(raw_content)


class OpenAICompatClient:
    """Minimal stdlib HTTP client for OpenAI-compatible /chat/completions."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: int = 90,
        max_retries: int = 2,
    ) -> None:
        self.endpoint = f"{base_url.rstrip('/')}/chat/completions"
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AssistantMessage:
        """Send a chat completion request and return the parsed assistant message."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.1,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "devjarvo/0.1.0",
        }

        data = self._post_with_retries(body, headers)
        return self._parse_response(data)

    def _post_with_retries(self, body: bytes, headers: dict[str, str]) -> dict[str, Any]:
        """Execute POST with exponential backoff on rate limits and transient errors."""
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(
                self.endpoint,
                data=body,
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                if exc.code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    delay = self._retry_delay(exc, attempt)
                    time.sleep(delay)
                    last_error = exc
                    continue
                raise LLMError(
                    f"LLM API HTTP {exc.code} from {self.endpoint}: {err_body[:500]}"
                ) from exc
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                if attempt < self.max_retries:
                    time.sleep(0.5 * (2**attempt))
                    last_error = exc
                    continue
                raise LLMError(
                    f"Failed to reach LLM API at {self.endpoint}: {exc}"
                ) from exc

        raise LLMError(f"LLM API request failed after retries: {last_error}")

    @staticmethod
    def _retry_delay(exc: urllib.error.HTTPError, attempt: int) -> float:
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        if retry_after:
            try:
                return max(0.1, min(float(retry_after), 10.0))
            except ValueError:
                pass
        return 0.5 * (2**attempt)

    @staticmethod
    def _parse_response(data: dict[str, Any]) -> AssistantMessage:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMError(f"Unexpected LLM response (missing choices): {data}")

        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise LLMError(f"Unexpected LLM response (missing message): {data}")

        content = _extract_text_content(message.get("content"))
        tool_calls: list[ToolCall] = []
        for idx, tc in enumerate(message.get("tool_calls") or []):
            fn = tc.get("function") or {}
            args = fn.get("arguments", "{}")
            if not isinstance(args, str):
                args = json.dumps(args)
            extra = {
                k: v for k, v in tc.items() if k not in {"id", "type", "function"}
            }
            tool_calls.append(
                ToolCall(
                    id=str(tc.get("id") or f"call_{idx}"),
                    name=str(fn.get("name") or ""),
                    arguments_json=args,
                    extra=extra,
                )
            )

        raw_usage = data.get("usage") or {}
        usage = {
            k: int(v)
            for k, v in raw_usage.items()
            if k in {"prompt_tokens", "completion_tokens", "total_tokens"}
            and isinstance(v, (int, float))
        }
        return AssistantMessage(content=content, tool_calls=tool_calls, usage=usage)
