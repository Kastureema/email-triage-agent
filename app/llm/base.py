"""Minimal LLM interface used by the offline mock and by test doubles (see chat_adapter.py).

Real providers go through LangChain's ChatOpenAI (factory.py). Anything that can, given a message history and
tool schemas, return text or tool calls can be wrapped as a LangChain chat model.
Messages use the OpenAI chat format: {"role": "system|user|assistant|tool", ...}.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""  # exact JSON string the model produced

    def __post_init__(self) -> None:
        if not self.raw_arguments:
            self.raw_arguments = json.dumps(self.arguments)


@dataclass
class LLMResponse:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMClient(Protocol):
    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse: ...
