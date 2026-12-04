from app.llm.base import LLMResponse, ToolCall


class ScriptedLLM:
    """Returns pre-written responses in order. Lets tests force exact model behaviour."""

    def __init__(self, turns: list[LLMResponse]) -> None:
        self.turns = list(turns)
        self.seen: list[list[dict]] = []
        self.tools: list[set[str]] = []  # tool names offered on each call

    async def chat(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        self.tools.append({t["function"]["name"] for t in tools})
        return self.turns.pop(0)


def call(name: str, **args) -> LLMResponse:
    return LLMResponse(tool_calls=[ToolCall(id=f"c_{name}", name=name, arguments=args)])


def text(s: str) -> LLMResponse:
    return LLMResponse(content=s)


TRIAGE_OK = dict(summary="s", reasoning="r")


# --- scripts for the two agents --------------------------------------------------------------------------------
TRIAGE_URGENT = dict(summary="s", classification="urgent", confidence=0.9, reasoning="r")
REPLY = dict(action_type="reply", draft="On it.", rationale="urgent")


def flow(triage=TRIAGE_URGENT, action=REPLY, lookup=True, draft=True):
    """Model turns, in call order, for one email: triage agent, then (unless the gate skips it) drafting agent."""
    t = [call("lookup_thread_history", sender="ceo@startup.com")] if lookup else []
    t.append(call("submit_triage", **triage))
    if draft:
        t.append(call("submit_action", **action))
    return t
