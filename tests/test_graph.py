"""The LangGraph workflow: triage agent -> gate -> drafting agent -> approval (interrupt) -> execute."""

import json

import pytest

from app.data import SAMPLE_EMAILS
from app.graph.workflow import TriageGraph
from app.llm.chat_adapter import LLMClientChatModel
from app.schemas import ArchiveAction, DelegateAction, ReplyAction
from app.workflow.service import Decision, RunConflict, TriageService

from .helpers import REPLY, TRIAGE_URGENT, ScriptedLLM, call, flow, text

EMAIL = SAMPLE_EMAILS[0]
LOW = dict(TRIAGE_URGENT, confidence=0.4)  # urgent + low confidence = high-stakes, low-confidence


@pytest.fixture
def cfg(settings, tmp_path):
    settings.database_path = str(tmp_path / "g.db")
    return settings


async def open_svc(settings, turns):
    llm = ScriptedLLM(turns)
    return await TriageService.open(settings, LLMClientChatModel(client=llm)), llm


# --- structure -----------------------------------------------------------------------------------------
async def test_graph_topology(cfg):
    svc, _ = await open_svc(cfg, [])
    try:
        g = svc.orch.graph.get_graph()
        assert {"triage", "drafting", "review", "finalize", "approval", "execute"} <= set(g.nodes)
        edges = {(e.source, e.target) for e in g.edges}
        assert ("finalize", "approval") in edges            # nothing reaches execute without passing approval
        assert not any(e[1] == "execute" and e[0] != "approval" for e in edges)
        assert "```" not in svc.orch.mermaid() and "approval" in svc.orch.mermaid()
    finally:
        await svc.close()


async def test_each_agent_gets_only_its_own_tools(cfg):
    svc, llm = await open_svc(cfg, flow())
    try:
        await svc.submit(EMAIL)
        assert llm.tools == [{"lookup_thread_history", "submit_triage"}, {"lookup_thread_history", "submit_triage"},
                             {"check_calendar", "submit_action"}]
    finally:
        await svc.close()


# --- behaviour of the two agents ---------------------------------------------------------------------------
async def test_proposal_combines_both_agents_and_traces_every_tool_call(cfg):
    svc, llm = await open_svc(cfg, flow())
    try:
        r = await svc.submit(EMAIL)
        p = r["proposal"]
        assert r["status"] == "pending_approval" and await svc.outbox() == []
        assert (p.classification, p.confidence, p.proposed_action.type) == ("urgent", 0.9, "reply")
        assert p.research_invoked and [(t.agent, t.tool) for t in p.trace] == [("triage", "lookup_thread_history")]
        # the tool result was really fed back to the triage model before it submitted
        assert any(m["role"] == "tool" and "open_escalation" in m["content"] for m in llm.seen[1])
    finally:
        await svc.close()


async def test_drafting_agent_receives_the_triage_result(cfg):
    svc, llm = await open_svc(cfg, flow())
    try:
        await svc.submit(EMAIL)
        blob = json.dumps(llm.seen[-1])
        assert "<triage>" in blob and '\\"classification\\": \\"urgent\\"' in blob
    finally:
        await svc.close()


async def test_override_is_reported_when_evidence_changes_the_label(cfg):
    t = dict(TRIAGE_URGENT, initial_classification="schedule")
    svc, _ = await open_svc(cfg, flow(triage=t))
    try:
        assert (await svc.submit(EMAIL))["proposal"].override_applied is True
    finally:
        await svc.close()


# --- the gate: policy in code ---------------------------------------------------------------------------------
async def test_low_confidence_high_stakes_skips_drafting_and_routes_to_a_human(cfg):
    # No drafting turn scripted: if the graph called the drafting model, ScriptedLLM would raise IndexError.
    svc, llm = await open_svc(cfg, flow(triage=LOW, draft=False))
    try:
        r = await svc.submit(EMAIL)
        p = r["proposal"]
        assert p.needs_human_review and p.proposed_action.type == "delegate"
        assert p.proposed_action.assignee == cfg.human_reviewer and "Policy" in p.reasoning
        assert not any("submit_action" in t for t in llm.tools) and llm.turns == []
        assert r["status"] == "pending_approval"  # even the escalation waits for a human decision
    finally:
        await svc.close()


async def test_low_confidence_informational_is_not_flagged(cfg):
    info = dict(TRIAGE_URGENT, classification="informational", confidence=0.3)
    svc, _ = await open_svc(cfg, flow(triage=info, action=dict(action_type="archive", rationale="r"), lookup=False))
    try:
        assert (await svc.submit(SAMPLE_EMAILS[1]))["proposal"].needs_human_review is False
    finally:
        await svc.close()


async def test_drafting_failure_degrades_to_human_review(cfg):
    # drafting agent never submits (3 text replies: initial + 2 nudges) -> routed to a human, not a failed run
    svc, _ = await open_svc(cfg, flow(draft=False) + [text("a"), text("b"), text("c")])
    try:
        r = await svc.submit(EMAIL)
        assert r["status"] == "pending_approval"
        assert r["proposal"].needs_human_review and "Drafting agent failed" in r["proposal"].reasoning
    finally:
        await svc.close()


# --- robustness against weak models ------------------------------------------------------------------------
async def test_agent_that_answers_in_text_is_nudged_then_succeeds(cfg):
    svc, llm = await open_svc(cfg, [text("I believe it is urgent."), call("submit_triage", **TRIAGE_URGENT),
                                    call("submit_action", **REPLY)])
    try:
        assert (await svc.submit(EMAIL))["status"] == "pending_approval"
        assert any(m["role"] == "user" and str(m["content"]).startswith("[nudge]") for m in llm.seen[1])
    finally:
        await svc.close()


async def test_invalid_tool_arguments_are_returned_to_the_model_to_fix(cfg):
    bad = dict(REPLY, draft=None)  # reply without a draft
    svc, llm = await open_svc(cfg, flow(action=bad) + [call("submit_action", **REPLY)])
    try:
        r = await svc.submit(EMAIL)
        assert r["proposal"].proposed_action.draft == "On it."
        assert any("requires: draft" in m["content"] for m in llm.seen[-1] if m["role"] == "tool")
    finally:
        await svc.close()


async def test_triage_agent_that_never_submits_fails_the_run_loudly(cfg):
    svc, _ = await open_svc(cfg, [text("a"), text("b"), text("c")])
    try:
        r = await svc.submit(EMAIL)
        assert r["status"] == "failed" and "submit_triage" in r["error"]
    finally:
        await svc.close()


# --- approval ---------------------------------------------------------------------------------------------
async def test_approve_executes_and_records_who_approved(cfg):
    svc, llm = await open_svc(cfg, flow())
    try:
        run = await svc.submit(EMAIL)
        done = await svc.decide(run["id"], Decision(decision="approve", reviewer="alice"))
        assert done["status"] == "executed" and llm.turns == []  # approving needs no further model call
        box = await svc.outbox()
        assert len(box) == 1 and box[0]["approved_by"] == "alice" and box[0]["email_id"] == EMAIL.id
    finally:
        await svc.close()


async def test_reject_executes_nothing(cfg):
    svc, _ = await open_svc(cfg, flow())
    try:
        run = await svc.submit(EMAIL)
        done = await svc.decide(run["id"], Decision(decision="reject", reviewer="alice", comment="nope"))
        assert done["status"] == "rejected" and await svc.outbox() == []
        with pytest.raises(RunConflict):
            await svc.decide(run["id"], Decision(decision="approve", reviewer="bob"))
    finally:
        await svc.close()


@pytest.mark.parametrize("action,expected", [
    (ReplyAction(draft="Mine."), {"type": "reply", "draft": "Mine."}),
    (ArchiveAction(), {"type": "archive"}),
])
async def test_edit_swaps_in_the_humans_action(cfg, action, expected):
    svc, _ = await open_svc(cfg, flow())
    try:
        run = await svc.submit(EMAIL)
        done = await svc.decide(run["id"], Decision(decision="edit", reviewer="a", action=action))
        assert done["status"] == "executed"
        assert json.loads((await svc.outbox())[0]["action_json"]) == expected
    finally:
        await svc.close()


async def test_invalid_edit_is_refused_and_the_run_keeps_waiting(cfg):
    svc, _ = await open_svc(cfg, flow())
    try:
        run = await svc.submit(EMAIL)
        with pytest.raises(ValueError):
            await svc.decide(run["id"], Decision(decision="edit", reviewer="a", action=DelegateAction(assignee="", note="")))
        assert (await svc.get(run["id"]))["status"] == "pending_approval" and await svc.outbox() == []
    finally:
        await svc.close()


async def test_pending_run_survives_restart_with_no_model_turns_left(cfg):
    a = await TriageService.open(cfg, LLMClientChatModel(client=ScriptedLLM(flow())))
    run = await a.submit(EMAIL)
    await a.close()
    b = await TriageService.open(cfg, LLMClientChatModel(client=ScriptedLLM([])))
    try:
        assert (await b.get(run["id"]))["status"] == "pending_approval"
        assert (await b.decide(run["id"], Decision(decision="approve", reviewer="a")))["status"] == "executed"
    finally:
        await b.close()


async def test_stateless_triage_has_no_pause_and_no_side_effect(cfg):
    llm = ScriptedLLM(flow())
    sent = []

    async def send(*a):
        sent.append(a)

    r = await TriageGraph(LLMClientChatModel(client=llm), cfg, None, send).triage(EMAIL)
    assert r.classification == "urgent" and r.research_invoked and r.proposed_action.type == "reply"
    assert sent == [] and llm.turns == []


async def test_placeholder_draft_is_returned_to_the_model_to_fix(cfg):
    bad = dict(REPLY, draft="Call check_calendar first to find a time")  # an instruction, not a reply
    svc, llm = await open_svc(cfg, flow(action=bad) + [call("submit_action", **REPLY)])
    try:
        r = await svc.submit(EMAIL)
        assert r["proposal"].proposed_action.draft == "On it."
        assert any("placeholder" in m["content"] for m in llm.seen[-1] if m["role"] == "tool")
    finally:
        await svc.close()


async def test_drafting_agent_that_loops_forever_degrades_to_a_human(cfg):
    loop = [call("check_calendar", date="2026-03-10")] * 60  # never submits; hits the recursion limit
    svc, _ = await open_svc(cfg, flow(draft=False) + loop)
    try:
        r = await svc.submit(EMAIL)
        assert r["status"] == "pending_approval"
        assert r["proposal"].needs_human_review and r["proposal"].proposed_action.type == "delegate"
    finally:
        await svc.close()
