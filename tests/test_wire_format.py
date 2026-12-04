"""Exercises the REAL LangChain ChatOpenAI + OpenAI SDK serialization against a fake OpenAI-compatible HTTP
backend (httpx MockTransport). Ollama and DeepSeek speak this exact wire format, so this proves the two agents in the LangGraph
workflow produce/consume valid tool-calling requests without any network or API key. It does NOT prove
how well a particular model chooses tools."""
import json

import httpx
from langchain_openai import ChatOpenAI

from app.data import SAMPLE_EMAILS
from app.graph.workflow import TriageGraph


def completion(*tool_calls):
    return {
        "id": "x", "object": "chat.completion", "created": 0, "model": "fake",
        "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": None,
            "tool_calls": [
                {"id": f"call_{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a) if not isinstance(a, str) else a}}
                for i, (n, a) in enumerate(tool_calls)
            ]}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def make_model(script):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(200, json=script.pop(0))

    model = ChatOpenAI(
        model="fake", base_url="http://fake/v1", api_key="k",
        http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return model, seen


TRIAGE = dict(summary="s", classification="urgent", confidence=0.9, reasoning="r")
REPLY = {"action_type": "reply", "draft": "On it.", "rationale": "r"}


def names(request_body) -> set[str]:
    return {t["function"]["name"] for t in request_body["tools"]}


async def test_full_flow_over_openai_wire_format(settings):
    model, seen = make_model([
        completion(("lookup_thread_history", {"sender": "ceo@startup.com"})),   # 0 triage agent
        completion(("submit_triage", TRIAGE)),                                   # 1 triage agent
        completion(("submit_action", REPLY)),                                    # 2 drafting agent
    ])
    r = await TriageGraph(model, settings).triage(SAMPLE_EMAILS[0])

    assert r.proposed_action.draft == "On it." and r.research_invoked and r.classification == "urgent"
    # our tool schemas reached the provider in function-calling format, with a different toolset per agent
    assert names(seen[0]) == {"lookup_thread_history", "submit_triage"}
    assert names(seen[2]) == {"check_calendar", "submit_action"}
    # the tool result went back as a role=tool message tied to the call id
    tool_msg = next(m for m in seen[1]["messages"] if m["role"] == "tool")
    assert tool_msg["tool_call_id"] == "call_0" and "open_escalation" in tool_msg["content"]
    # the drafting agent was handed the triage agent's findings
    assert "<triage>" in json.dumps(seen[2]["messages"])


async def test_malformed_tool_json_is_recovered(settings):
    model, seen = make_model([
        completion(("submit_triage", '{"summary": ')),  # truncated JSON, as small local models sometimes emit
        completion(("submit_triage", {**TRIAGE, "classification": "informational"})),
        completion(("submit_action", {"action_type": "archive", "rationale": "r"})),
    ])
    r = await TriageGraph(model, settings).triage(SAMPLE_EMAILS[1])
    assert r.classification == "informational"
    nudge = [m for m in seen[1]["messages"] if m["role"] == "user" and str(m["content"]).startswith("[nudge]")]
    assert nudge and "malformed JSON" in nudge[0]["content"]  # the model was told what went wrong


async def test_check_model_detects_tool_support_and_its_absence():
    from app.check_model import check

    good, _ = make_model([completion(("add", {"a": 17, "b": 25}))])
    assert (await check(good))[0] is True

    plain = {"id": "x", "object": "chat.completion", "created": 0, "model": "f", "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
             "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "It is 42."}}]}
    bad, _ = make_model([plain])
    ok, detail = await check(bad)
    assert ok is False and "plain text" in detail
