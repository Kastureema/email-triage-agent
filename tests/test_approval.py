"""The human-approval workflow: nothing is sent until a human decides; state survives restarts."""

import asyncio

import httpx
import pytest

from app.auth import get_reviewer_keys
from app.data import SAMPLE_EMAILS
from app.llm.chat_adapter import LLMClientChatModel
from app.llm.mock_client import MockLLM
from app.main import app, get_service
from app.schemas import ReplyAction
from app.workflow.service import Decision, RunConflict, RunNotFound, TriageService


@pytest.fixture
def db_path(tmp_path, settings):
    settings.database_path = str(tmp_path / "t.db")
    return settings.database_path


@pytest.fixture
async def svc(settings, db_path):
    s = await TriageService.open(settings, LLMClientChatModel(client=MockLLM()))
    yield s
    await s.close()


async def test_nothing_is_sent_before_a_decision(svc):
    run = await svc.submit(SAMPLE_EMAILS[0])
    assert run["status"] == "pending_approval"
    assert run["proposal"] is not None
    assert await svc.outbox() == []  # the whole point of the gate


async def test_approve_sends_exactly_the_proposal(svc):
    run = await svc.submit(SAMPLE_EMAILS[0])
    done = await svc.decide(run["id"], Decision(decision="approve", reviewer="alice"))
    assert done["status"] == "executed" and done["reviewer"] == "alice"
    box = await svc.outbox()
    assert len(box) == 1 and box[0]["run_id"] == run["id"] and box[0]["approved_by"] == "alice"
    assert run["proposal"].proposed_action.model_dump(mode="json") == __import__("json").loads(box[0]["action_json"])


async def test_reject_sends_nothing(svc):
    run = await svc.submit(SAMPLE_EMAILS[0])
    done = await svc.decide(run["id"], Decision(decision="reject", reviewer="alice", comment="wrong tone"))
    assert done["status"] == "rejected" and done["comment"] == "wrong tone"
    assert await svc.outbox() == []


async def test_edit_sends_the_humans_version_not_the_models(svc):
    run = await svc.submit(SAMPLE_EMAILS[0])
    mine = ReplyAction(draft="My own wording.")
    done = await svc.decide(run["id"], Decision(decision="edit", reviewer="alice", action=mine))
    assert done["status"] == "executed"
    import json
    assert json.loads((await svc.outbox())[0]["action_json"])["draft"] == "My own wording."


async def test_second_decision_is_refused_and_nothing_is_sent_twice(svc):
    run = await svc.submit(SAMPLE_EMAILS[0])
    await svc.decide(run["id"], Decision(decision="approve", reviewer="a"))
    with pytest.raises(RunConflict):
        await svc.decide(run["id"], Decision(decision="reject", reviewer="b"))
    assert len(await svc.outbox()) == 1


async def test_concurrent_decisions_exactly_one_wins(svc):
    run = await svc.submit(SAMPLE_EMAILS[0])
    results = await asyncio.gather(
        *(svc.decide(run["id"], Decision(decision="approve", reviewer=f"r{i}")) for i in range(5)),
        return_exceptions=True,
    )
    assert sum(isinstance(r, dict) for r in results) == 1
    assert sum(isinstance(r, RunConflict) for r in results) == 4
    assert len(await svc.outbox()) == 1


async def test_edit_requires_an_action_and_unknown_run_404(svc):
    run = await svc.submit(SAMPLE_EMAILS[0])
    with pytest.raises(ValueError):
        await svc.decide(run["id"], Decision(decision="edit", reviewer="a"))
    with pytest.raises(ValueError):
        await svc.decide(run["id"], Decision(decision="maybe", reviewer="a"))
    with pytest.raises(RunNotFound):
        await svc.decide("nope", Decision(decision="approve", reviewer="a"))
    # a bad request must not consume the pending approval
    assert (await svc.get(run["id"]))["status"] == "pending_approval"


async def test_pending_run_survives_a_process_restart(settings, db_path):
    a = await TriageService.open(settings, LLMClientChatModel(client=MockLLM()))
    run = await a.submit(SAMPLE_EMAILS[0])
    await a.close()  # "process dies"

    b = await TriageService.open(settings, LLMClientChatModel(client=MockLLM()))  # "new process"
    try:
        assert (await b.get(run["id"]))["status"] == "pending_approval"
        done = await b.decide(run["id"], Decision(decision="approve", reviewer="alice"))
        assert done["status"] == "executed" and len(await b.outbox()) == 1
    finally:
        await b.close()


async def test_crash_between_claim_and_finish_is_recovered(settings, db_path):
    a = await TriageService.open(settings, LLMClientChatModel(client=MockLLM()))
    run = await a.submit(SAMPLE_EMAILS[0])
    assert await a.store.claim(run["id"])  # simulate dying right after claiming
    await a.close()
    b = await TriageService.open(settings, LLMClientChatModel(client=MockLLM()))
    try:
        assert (await b.get(run["id"]))["status"] == "pending_approval"  # graph never resumed -> still waiting
        await b.decide(run["id"], Decision(decision="approve", reviewer="a"))
    finally:
        await b.close()


async def test_failed_model_marks_run_failed_not_pending(settings, db_path):
    class Boom:
        async def chat(self, messages, tools):
            raise RuntimeError("model down")

    s = await TriageService.open(settings, LLMClientChatModel(client=Boom()))
    try:
        run = await s.submit(SAMPLE_EMAILS[0])
        assert run["status"] == "failed" and "model down" in run["error"]
        with pytest.raises(RunConflict):
            await s.decide(run["id"], Decision(decision="approve", reviewer="a"))
    finally:
        await s.close()


# --- HTTP layer (async client: same event loop as the service) ------------------
@pytest.fixture
async def c(svc):
    app.dependency_overrides[get_service] = lambda: svc
    app.dependency_overrides[get_reviewer_keys] = lambda: {"alice-key": "alice", "bob-key": "bob"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t",
                                 headers={"X-API-Key": "alice-key"}) as client:
        yield client
    app.dependency_overrides.clear()


def email_json(i=0):
    return SAMPLE_EMAILS[i].model_dump(mode="json", by_alias=True)


async def test_http_happy_path(c):
    r = await c.post("/api/runs", json=email_json())
    assert r.status_code == 201 and r.json()["status"] == "pending_approval"
    rid = r.json()["id"]
    assert (await c.get("/api/outbox")).json() == []
    pend = (await c.get("/api/runs", params={"status": "pending_approval"})).json()
    assert [x["id"] for x in pend] == [rid]
    d = await c.post(f"/api/runs/{rid}/decision", json={"decision": "approve"})
    assert d.status_code == 200 and d.json()["status"] == "executed"
    assert len((await c.get("/api/outbox")).json()) == 1


async def test_http_error_codes(c):
    assert (await c.get("/api/runs/nope")).status_code == 404
    assert (await c.post("/api/runs/nope/decision", json={"decision": "approve"})).status_code == 404
    rid = (await c.post("/api/runs", json=email_json())).json()["id"]
    assert (await c.post(f"/api/runs/{rid}/decision", json={"decision": "edit"})).status_code == 422
    assert (await c.post(f"/api/runs/{rid}/decision", json={"decision": "reject"})).status_code == 200
    assert (await c.post(f"/api/runs/{rid}/decision", json={"decision": "approve"})).status_code == 409
    assert (await c.get("/api/outbox")).json() == []


async def test_http_edit_with_typed_action(c):
    rid = (await c.post("/api/runs", json=email_json())).json()["id"]
    d = await c.post(f"/api/runs/{rid}/decision", json={
        "decision": "edit", "action": {"type": "reply", "draft": "hi there"}})
    assert d.status_code == 200
    assert "hi there" in (await c.get("/api/outbox")).json()[0]["action_json"]
    bad = (await c.post("/api/runs", json=email_json(1))).json()["id"]
    r = await c.post(f"/api/runs/{bad}/decision", json={"decision": "edit", "action": {"type": "explode"}})
    assert r.status_code == 422


async def test_outbox_send_is_idempotent_per_run(svc):
    await svc.store.send("r1", "e1", {"type": "archive"}, "a")
    await svc.store.send("r1", "e1", {"type": "archive"}, "b")  # replayed (e.g. retried resume)
    box = await svc.outbox()
    assert len(box) == 1 and box[0]["approved_by"] == "a"


# --- who is the reviewer? (identity comes from the API key) ---------------------------------------------------
async def test_http_reviewer_comes_from_the_key_not_the_body(c):
    rid = (await c.post("/api/runs", json=email_json())).json()["id"]
    d = await c.post(f"/api/runs/{rid}/decision", json={"decision": "approve"}, headers={"X-API-Key": "bob-key"})
    assert d.status_code == 200 and d.json()["reviewer"] == "bob"
    assert (await c.get("/api/outbox")).json()[0]["approved_by"] == "bob"


async def test_http_a_reviewer_name_in_the_body_is_refused(c):
    rid = (await c.post("/api/runs", json=email_json())).json()["id"]
    r = await c.post(f"/api/runs/{rid}/decision", json={"decision": "approve", "reviewer": "ceo@company.com"})
    assert r.status_code == 422
    assert (await c.get("/api/outbox")).json() == []  # nothing was sent


async def test_http_decision_without_a_key_changes_nothing(c):
    rid = (await c.post("/api/runs", json=email_json())).json()["id"]
    r = await c.post(f"/api/runs/{rid}/decision", json={"decision": "approve"}, headers={"X-API-Key": "nope"})
    assert r.status_code == 401
    assert (await c.get(f"/api/runs/{rid}")).json()["status"] == "pending_approval"
