"""Adapter: any of our simple `LLMClient`s  ->  a LangChain chat model.

Why it exists: LangGraph nodes talk to LangChain `BaseChatModel`s. Real providers use
`ChatOpenAI` directly (see factory.py). This adapter lets the offline mock, and the
scripted models used in tests, run through the *same* graph code paths.
"""

from __future__ import annotations

import json
from typing import Any, Sequence

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from .base import LLMClient


def to_openai_messages(messages: Sequence[BaseMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if isinstance(m, SystemMessage):
            out.append({"role": "system", "content": m.content})
        elif isinstance(m, HumanMessage):
            out.append({"role": "user", "content": m.content})
        elif isinstance(m, ToolMessage):
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
        elif isinstance(m, AIMessage):
            msg: dict[str, Any] = {"role": "assistant", "content": m.content or None}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                    for c in m.tool_calls
                ]
            out.append(msg)
        else:  # pragma: no cover
            raise TypeError(f"unsupported message type {type(m).__name__}")
    return out


class LLMClientChatModel(BaseChatModel):
    client: Any
    tools: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "llm-client-adapter"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "LLMClientChatModel":
        # Accept OpenAI-format dicts (our ToolRegistry) and LangChain tools (create_agent).
        from langchain_core.utils.function_calling import convert_to_openai_tool

        conv = [t if isinstance(t, dict) and "function" in t else convert_to_openai_tool(t) for t in tools]
        return self.model_copy(update={"tools": conv})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:  # pragma: no cover
        raise NotImplementedError("async only; use ainvoke")

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        resp = await self.client.chat(to_openai_messages(messages), self.tools)
        ai = AIMessage(
            content=resp.content or "",
            tool_calls=[{"name": c.name, "args": c.arguments, "id": c.id, "type": "tool_call"} for c in resp.tool_calls],
        )
        return ChatResult(generations=[ChatGeneration(message=ai)])


# Narrow the public type for IDEs
LLMClientChatModel.model_rebuild()
_ = LLMClient  # re-exported for type readers
