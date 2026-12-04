"""Run one tool-calling agent to completion and return its structured result + a trace of its tool calls.

A subagent is just `create_agent(...)` with (a) its own system prompt and (b) its own small toolset, plus a
*terminal* tool (`submit_*`) whose validated arguments are the agent's structured output. Code ends the run as
soon as the terminal tool succeeds, so a specialist can't wander on.
"""

from __future__ import annotations

import json
from typing import Any, Callable, TypeVar

from langchain.agents import create_agent
from langchain.agents.middleware import after_model, before_model
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool, ToolException
from pydantic import BaseModel

from ..schemas import TraceStep

T = TypeVar("T", bound=BaseModel)


class AgentError(Exception):
    """A (sub)agent could not produce a usable result."""


def stop_after_success(tool_name: str):
    @before_model(can_jump_to=["end"])
    def _stop(state, runtime):
        last = state["messages"][-1]
        if isinstance(last, ToolMessage) and last.name == tool_name and last.status != "error":
            return {"jump_to": "end"}
        return None

    return _stop


def nudge_until_done(hint: str, done: Callable[[list], bool], max_nudges: int = 2):
    """If the model replies with text (or malformed tool JSON) instead of a tool call, push it back, a bounded
    number of times. Small local models do this regularly; without it the run would just end empty-handed."""

    @after_model(can_jump_to=["model"])
    def _nudge(state, runtime):
        msgs = state["messages"]
        last = msgs[-1]
        if not isinstance(last, AIMessage) or last.tool_calls or done(msgs):
            return None
        if sum(1 for m in msgs if isinstance(m, HumanMessage) and str(m.content).startswith("[nudge]")) >= max_nudges:
            return None
        why = "your last tool call had malformed JSON arguments" if last.invalid_tool_calls else "you replied with text instead of calling a tool"
        return {"messages": [HumanMessage(f"[nudge] {why}. Call {hint} now.")], "jump_to": "model"}

    return _nudge


def trace_from_messages(messages, agent: str, skip: str | None = None) -> list[TraceStep]:
    results = {m.tool_call_id: m for m in messages if isinstance(m, ToolMessage)}
    steps: list[TraceStep] = []
    for m in messages:
        if not isinstance(m, AIMessage):
            continue
        for c in m.tool_calls:
            if c["name"] == skip:
                continue
            r = results.get(c["id"])
            try:
                val: Any = json.loads(r.content) if r is not None else None
            except (TypeError, ValueError):
                val = r.content if r is not None else None
            steps.append(TraceStep(agent=agent, step=len(steps) + 1, kind="tool_call", tool=c["name"],
                                   arguments=c["args"], result=val, ok=None if r is None else r.status != "error"))
    return steps


async def run_subagent(
    *,
    model: BaseChatModel,
    name: str,
    system: str,
    user: str,
    tools: list[StructuredTool],
    submit_name: str,
    submit_schema: type[T],
    submit_description: str,
    recursion_limit: int,
) -> tuple[T, list[TraceStep]]:
    submitted: list[T] = []

    async def submit(**kw: Any) -> str:
        value = submit_schema(**kw)
        if hasattr(value, "check"):
            try:
                value.check()
            except ValueError as e:
                raise ToolException(str(e)) from e  # shown to the model verbatim so it can fix and resubmit
        submitted.append(value)
        return "recorded"

    submit_tool = StructuredTool.from_function(
        coroutine=submit, name=submit_name, description=submit_description, args_schema=submit_schema
    )
    submit_tool.handle_tool_error = True
    agent = create_agent(
        model, tools=[*tools, submit_tool], system_prompt=system, middleware=[stop_after_success(submit_name), nudge_until_done(submit_name, lambda msgs: False)]
    )
    out = await agent.ainvoke({"messages": [HumanMessage(user)]}, {"recursion_limit": recursion_limit})
    if not submitted:
        raise AgentError(f"{name} agent finished without calling {submit_name}")
    return submitted[-1], trace_from_messages(out["messages"], name, skip=submit_name)
