"""The whole workflow as one small LangGraph graph.

      START -> triage --(gate: plain code)--+--> drafting --+--> finalize -> approval -> execute -> END
                                            |    (failed)   |                  |
                                            +--> review <---+                  +--(reject)--------> END

  triage     a tool-calling agent (lookup_thread_history, submit_triage)      -> classification + confidence
  gate       conditional edge, plain code: high-stakes AND low confidence -> review, else drafting
  drafting   a tool-calling agent (check_calendar, submit_action)             -> proposed action
  review     plain code: propose "delegate to a human" (no model call)
  finalize   plain code: assemble the TriageResult shown to the reviewer
  approval   `interrupt()`: the run PAUSES here; its state is saved by the SQLite checkpointer
  execute    the only side effect (writes to the outbox); runs only after approve / edit

Each agent node is a LangChain `create_agent` (see subagents.py). Everything that decides *routing* is code, so a model
cannot skip the gate or the approval. `execute` is its own node because a resumed node re-runs from its top: a side effect
next to `interrupt()` could run twice.
"""

from __future__ import annotations

import logging
import operator
from typing import Annotated, Any, Awaitable, Callable, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import TypeAdapter

from ..agent import prompts
from ..agent.policy import low_confidence_note, needs_human_review
from ..agent.subagents import AgentError, run_subagent
from ..config import Settings
from ..schemas import Email, ProposedAction, TraceStep, TriageResult
from ..tools.builtin import (
    ActionArgs,
    CheckCalendarArgs,
    LookupThreadHistoryArgs,
    SubmitTriageArgs,
    action_to_args,
    check_calendar,
    lookup_thread_history,
)

log = logging.getLogger(__name__)

# send(run_id, email_id, action_json, reviewer): the side effect; must be idempotent per run_id
Sender = Callable[[str, str, dict, str], Awaitable[None]]
_action = TypeAdapter(ProposedAction)


class State(TypedDict):
    email: Email
    decision: SubmitTriageArgs | None
    drafted: ActionArgs | None
    needs_review: bool
    note: str
    trace: Annotated[list[TraceStep], operator.add]  # reducer: both agents append, nothing is overwritten
    result: TriageResult | None
    approval: dict | None  # the human's answer: {"decision", "reviewer", "comment", "action"?}
    final_action: ProposedAction | None


def _renumber(trace: list[TraceStep]) -> list[TraceStep]:
    return [t.model_copy(update={"step": i + 1}) for i, t in enumerate(trace)]


class TriageGraph:
    """start / resume / pending for the approval API, and triage() for stateless use (evals)."""

    def __init__(self, model: BaseChatModel, settings: Settings, checkpointer=None, send: Sender | None = None) -> None:
        self.model, self.settings, self._send = model, settings, send
        self.graph = self._build(with_approval=True, checkpointer=checkpointer) if checkpointer is not None else None
        self._plain = self._build(with_approval=False, checkpointer=None)  # no pause, no side effect

    # ---- the graph --------------------------------------------------------------------------------------------
    def _build(self, *, with_approval: bool, checkpointer):
        s, model = self.settings, self.model
        limit = s.max_agent_steps * 4 + 10

        async def triage(state: State) -> dict:
            decision, trace = await run_subagent(
                model=model, name="triage", system=prompts.TRIAGE, user=prompts.triage_prompt(state["email"]),
                tools=[StructuredTool.from_function(
                    func=lambda sender: lookup_thread_history(LookupThreadHistoryArgs(sender=sender)),
                    name="lookup_thread_history", args_schema=LookupThreadHistoryArgs,
                    description="Look up prior history with a sender: whether there is an open escalation and how many "
                    "prior threads exist. Use when the sender's history could change how urgent this email is.")],
                submit_name="submit_triage", submit_schema=SubmitTriageArgs,
                submit_description="Submit your final triage decision. Call exactly once, when you are done.",
                recursion_limit=limit)
            return {"decision": decision, "trace": trace}

        def gate(state: State) -> str:  # conditional edge = the policy gate (no model involved)
            return "review" if needs_human_review(state["decision"], s) else "drafting"

        async def drafting(state: State) -> dict:
            try:
                action, trace = await run_subagent(
                    model=model, name="drafting", system=prompts.DRAFTING,
                    user=prompts.drafting_prompt(state["email"], state["decision"]),
                    tools=[StructuredTool.from_function(
                        func=lambda date: check_calendar(CheckCalendarArgs(date=date)),
                        name="check_calendar", args_schema=CheckCalendarArgs,
                        description="Return free meeting slots for a given date. Use before proposing a meeting time.")],
                    submit_name="submit_action", submit_schema=ActionArgs,
                    submit_description="Submit the final proposed action. Call exactly once, when you are done.",
                    recursion_limit=limit)
            except (AgentError, GraphRecursionError) as e:  # failed or looped past the step cap: degrade safely, a human takes it
                log.warning("drafting failed: %s", e)
                return {"needs_review": True, "note": f"Drafting agent failed ({e}); routed to a human."}
            return {"drafted": action, "trace": trace}

        def after_drafting(state: State) -> str:
            return "review" if state["needs_review"] else "finalize"

        def review(state: State) -> dict:
            return {"needs_review": True, "note": state["note"] or low_confidence_note(state["decision"])}

        def finalize(state: State) -> dict:
            d, email = state["decision"], state["email"]
            trace = _renumber(state["trace"])
            if state["needs_review"]:
                action = ActionArgs(action_type="delegate", assignee=s.human_reviewer, note=state["note"],
                                    rationale=f"Policy: {state['note']}")
                reasoning = d.reasoning + f" | Policy: {state['note']}"
            else:
                action = state["drafted"]
                reasoning = d.reasoning + f" | Drafting: {action.rationale}"
            return {"result": TriageResult(
                email_id=email.id, summary=d.summary, classification=d.classification, confidence=d.confidence,
                proposed_action=action.to_action(), reasoning=reasoning,
                research_invoked=any(t.agent == "triage" and t.tool == "lookup_thread_history" for t in trace),
                override_applied=d.initial_classification is not None and d.initial_classification != d.classification,
                needs_human_review=state["needs_review"], trace=trace)}

        def approval(state: State) -> dict:
            # PAUSES here. The value later given to Command(resume=...) becomes interrupt()'s return value.
            answer = interrupt({"email_id": state["email"].id, "proposal": state["result"].model_dump(mode="json")})
            if answer.get("decision") not in ("approve", "edit", "reject"):
                raise ValueError(f"unknown decision {answer.get('decision')!r}")
            return {"approval": answer}

        def after_approval(state: State) -> str:
            return "execute" if state["approval"]["decision"] in ("approve", "edit") else END

        async def execute(state: State, config: RunnableConfig) -> dict:
            a = state["approval"]
            action = _action.validate_python(a["action"]) if a["decision"] == "edit" else state["result"].proposed_action
            await self._send(config["configurable"]["thread_id"], state["email"].id,
                             action.model_dump(mode="json"), a["reviewer"])
            return {"final_action": action}

        g = StateGraph(State)
        for name, fn in [("triage", triage), ("drafting", drafting), ("review", review), ("finalize", finalize)]:
            g.add_node(name, fn)
        g.add_edge(START, "triage")
        g.add_conditional_edges("triage", gate, {"drafting": "drafting", "review": "review"})
        g.add_conditional_edges("drafting", after_drafting, {"review": "review", "finalize": "finalize"})
        g.add_edge("review", "finalize")
        if with_approval:
            g.add_node("approval", approval)
            g.add_node("execute", execute)
            g.add_edge("finalize", "approval")
            g.add_conditional_edges("approval", after_approval, {"execute": "execute", END: END})
            g.add_edge("execute", END)
        else:
            g.add_edge("finalize", END)
        return g.compile(checkpointer=checkpointer)

    # ---- helpers ----------------------------------------------------------------------------------------------
    @staticmethod
    def _initial(email: Email) -> dict:
        return {"email": email, "decision": None, "drafted": None, "needs_review": False, "note": "",
                "trace": [], "result": None, "approval": None, "final_action": None}

    @staticmethod
    def _cfg(run_id: str) -> dict:
        return {"configurable": {"thread_id": run_id}, "recursion_limit": 25}

    # ---- public API (what TriageService calls) ---------------------------------------------------------------------
    async def start(self, run_id: str, email: Email) -> TriageResult:
        """Run until the approval interrupt; returns the proposal awaiting a human. Nothing is sent."""
        out = await self.graph.ainvoke(self._initial(email), self._cfg(run_id))
        return out["result"]

    async def resume(self, run_id: str, answer: dict) -> str:
        """Deliver the human's decision; `execute` runs if approved/edited. Returns 'executed' | 'rejected'."""
        if answer["decision"] == "edit":  # validate BEFORE resuming, so a bad edit leaves the run waiting
            action = _action.validate_python(answer["action"])
            ActionArgs.model_validate(action_to_args(action)).check()
        await self.graph.ainvoke(Command(resume=answer), self._cfg(run_id))
        return "rejected" if answer["decision"] == "reject" else "executed"

    async def pending(self, run_id: str) -> bool:
        """Is this run currently paused at the approval gate? (reads the checkpoint)"""
        snap = await self.graph.aget_state(self._cfg(run_id))
        return "approval" in snap.next

    async def triage(self, email: Email) -> TriageResult:
        """Stateless: same agents and gate, no pause, no side effect. Used by /api/triage and the eval."""
        out = await self._plain.ainvoke(self._initial(email), {"recursion_limit": 25})
        return out["result"]

    def mermaid(self) -> str:
        return (self.graph or self._plain).get_graph().draw_mermaid()
