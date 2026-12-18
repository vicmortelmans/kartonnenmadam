"""OpenAI-compatible LLM client (Groq first).

The client only interprets language and writes prose.  Game legality, turn
order and scores remain in the deterministic engine.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    pass


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]


_TEXT_TOOL_CALL_RE = re.compile(
    r"<tool_call>\s*(.*?)\s*</tool_call>", flags=re.IGNORECASE | re.DOTALL
)


def parse_text_tool_call(content: Any) -> ToolCall | None:
    """Parse the textual tool-call form emitted by some providers.

    DeepSeek/OpenRouter can return ``<tool_call>web_search
    {"query": "..."}</tool_call>`` in ``message.content`` instead of the
    OpenAI ``message.tool_calls`` field. Treat it as a real tool request so the
    agent executes it rather than reading XML aloud.
    """
    if not isinstance(content, str):
        return None
    match = _TEXT_TOOL_CALL_RE.search(content)
    if not match:
        return None
    body = match.group(1).strip()
    if not body:
        return None
    name = ""
    arguments: Any = {}
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        raw_name = data.get("name") or data.get("tool")
        raw_arguments = data.get("arguments", data.get("parameters"))
        if isinstance(raw_name, str) and raw_name:
            name = raw_name
            arguments = raw_arguments if raw_arguments is not None else {}
    if not name:
        match = re.match(
            r"([A-Za-z_][A-Za-z0-9_.-]*)\s*(?:\n|:)?\s*(\{.*\})",
            body,
            flags=re.DOTALL,
        )
        if match:
            name = match.group(1)
            try:
                arguments = json.loads(match.group(2))
            except json.JSONDecodeError:
                return None
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", body):
            name = body
    if not name:
        return None
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return None
    if not isinstance(arguments, dict):
        return None
    return ToolCall(name=name, arguments=arguments)


class LLMClient(Protocol):
    def decide(
        self, system: str, user: str, tools: list[dict[str, Any]]
    ) -> ToolCall | None:
        ...

    def narrate(self, system: str, user: str) -> str:
        ...

    def chat(
        self, system: str, user: str, history: list[dict[str, str]] | None = None
    ) -> str:
        ...


class GroqLLM:
    def __init__(self, settings: Settings):
        self.base_url = settings.llm_base_url.rstrip("/")
        self.api_key = settings.llm_api_key
        self.model = settings.llm_model
        self.quality_model = settings.llm_model_quality
        self.use_quality = settings.llm_quality
        self.timeout = settings.llm_timeout
        self.temperature = settings.llm_temperature
        self.max_tokens = settings.llm_max_tokens
        self.reasoning_effort = settings.llm_reasoning_effort
        if not self.api_key:
            raise LLMError("no LLM API key configured")

    @property
    def selected_model(self) -> str:
        return self.quality_model if self.use_quality else self.model

    def _add_reasoning(self, payload: dict[str, Any]) -> None:
        """Use each provider's spelling for the reasoning parameter."""
        if not self.reasoning_effort:
            return
        if "openrouter.ai" in self.base_url:
            payload["reasoning"] = {"effort": self.reasoning_effort}
        else:
            payload["reasoning_effort"] = self.reasoning_effort

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.base_url}/chat/completions"
        last_error: Exception | None = None
        for attempt in (1, 2):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    response = client.post(url, headers=headers, json=payload)
                if response.status_code in {429, 500, 502, 503, 504}:
                    last_error = LLMError(
                        f"LLM HTTP {response.status_code}: "
                        f"{response.text[:200]}"
                    )
                    if attempt == 1:
                        time.sleep(0.7)
                        continue
                if response.status_code >= 400:
                    raise LLMError(
                        f"LLM HTTP {response.status_code}: "
                        f"{response.text[:500]}"
                    )
                return response.json()
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt == 1:
                    time.sleep(0.7)
                    continue
                break
        raise LLMError(f"LLM request failed: {last_error}")

    def decide(
        self, system: str, user: str, tools: list[dict[str, Any]]
    ) -> ToolCall | None:
        payload = {
            "model": self.selected_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0.2,
            "max_tokens": self.max_tokens,
            "parallel_tool_calls": False,
        }
        self._add_reasoning(payload)
        data = self._post(payload)
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected LLM response: {data}") from exc
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            return parse_text_tool_call(message.get("content"))
        function = tool_calls[0].get("function", {})
        name = function.get("name", "")
        arguments = function.get("arguments") or "{}"
        try:
            parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
        except json.JSONDecodeError as exc:
            raise LLMError(f"invalid tool arguments: {arguments}") from exc
        if not isinstance(parsed, dict):
            raise LLMError("tool arguments must be an object")
        return ToolCall(name=name, arguments=parsed)

    def narrate(self, system: str, user: str) -> str:
        payload = {
            "model": self.selected_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.5,
            "max_tokens": max(512, self.max_tokens),
        }
        self._add_reasoning(payload)
        data = self._post(payload)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected narration response: {data}") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError("empty narration")
        return content.strip()

    def chat(
        self, system: str, user: str, history: list[dict[str, str]] | None = None
    ) -> str:
        """Short, spoken-style general conversation without tool side effects."""
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system}
        ]
        for item in (history or [])[-10:]:
            role = str(item.get("role", ""))
            text = str(item.get("text", "")).strip()
            if role in {"user", "assistant"} and text:
                messages.append({"role": role, "content": text})
        messages.append({"role": "user", "content": user})
        payload = {
            "model": self.selected_model,
            "messages": messages,
            "temperature": 0.4,
            "max_tokens": max(256, self.max_tokens),
            "tool_choice": "none",
        }
        self._add_reasoning(payload)
        data = self._post(payload)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected chat response: {data}") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError("empty chat response")
        return content.strip()
