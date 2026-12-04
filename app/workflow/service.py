"""TriageService: the application layer between the HTTP API and the LangGraph workflow."""

from __future__ import annotations

import logging
import uuid

from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import BaseModel, TypeAdapter

from ..config import Settings
from ..graph.workflow import TriageGraph
from ..schemas import Email, ProposedAction, TriageResult
from .store import Store, connect

log = logging.getLogger(__name__)
_action = TypeAdapter(ProposedAction)


class RunNotFound(Exception): ...
class RunConflict(Exception):
    """The run is not waiting for a decision (already decided, still running, or failed)."""


class Decision(BaseModel):
    decision: str  # approve | edit | reject
    reviewer: str
    comment: str = ""
    action: ProposedAction | None = None  # required when decision == "edit"


class TriageService:
    def __init__(self, store: Store, orchestrator: TriageGraph) -> None:
        self.store = store
        self.orch = orchestrator

    @classmethod
    async def open(cls, settings: Settings, model: BaseChatModel) -> "TriageService":
        db = await connect(settings.database_path)
        store = Store(db)

        # Graph state holds our own Pydantic types; allow-list them for checkpoint deserialization.
        serde = JsonPlusSerializer(allowed_msgpack_modules=[
            ("app.schemas", n) for n in ("Email", "TraceStep", "TriageResult", "ReplyAction", "ScheduleAction",
                                         "DelegateAction", "ArchiveAction", "IgnoreAction")
        ] + [("app.tools.builtin", "SubmitTriageArgs"), ("app.tools.builtin", "ActionArgs")])
        saver = AsyncSqliteSaver(db, serde=serde)  # same file; shares the connection
        await saver.setup()
        orch = TriageGraph(model, settings, saver, store.send)
        svc = cls(store, orch)
        await svc.recover()
        return svc

    async def close(self) -> None:
        await self.store.db.close()

    # -- commands ---------------------------------------------------------
    async def submit(self, email: Email) -> dict:
        run_id = uuid.uuid4().hex
        await self.store.create_run(run_id, email.id, email.model_dump_json(by_alias=True))
        try:
            proposal = await self.orch.start(run_id, email)
        except Exception as e:
            log.exception("run %s failed", run_id)
            await self.store.update(run_id, status="failed", error=f"{type(e).__name__}: {e}")
            return await self.get(run_id)
        await self.store.update(run_id, status="pending_approval", proposal_json=proposal.model_dump_json())
        return await self.get(run_id)

    async def decide(self, run_id: str, d: Decision) -> dict:
        if d.decision not in ("approve", "edit", "reject"):
            raise ValueError("decision must be approve, edit or reject")
        if d.decision == "edit" and d.action is None:
            raise ValueError("decision 'edit' needs an action")
        if await self.store.get(run_id) is None:
            raise RunNotFound(run_id)
        if not await self.store.claim(run_id):  # atomic: two reviewers can't both win
            raise RunConflict(f"run {run_id} is not awaiting approval")
        answer = {"decision": d.decision, "reviewer": d.reviewer, "comment": d.comment}
        if d.action is not None and d.decision == "edit":
            answer["action"] = d.action.model_dump(mode="json")
        try:
            outcome = await self.orch.resume(run_id, answer)
        except Exception as e:
            # Nothing was executed (or the send is idempotent), so go back to waiting.
            log.exception("resume %s failed", run_id)
            await self.store.update(run_id, status="pending_approval", error=f"{type(e).__name__}: {e}")
            raise
        await self.store.update(
            run_id, status=outcome, decision=d.decision, reviewer=d.reviewer, comment=d.comment, error=None,
        )
        return await self.get(run_id)

    async def recover(self) -> None:
        """After a crash/restart: fix runs the process died in the middle of."""
        for r in await self.store.list():
            if r["status"] == "deciding":
                # Died between claim and completion. Ask the checkpoint where the graph really is.
                still_paused = await self.orch.pending(r["id"])
                if still_paused:
                    status = "pending_approval"
                else:  # graph finished: it either sent (outbox row) or was rejected
                    status = "executed" if await self.store.has_sent(r["id"]) else "rejected"
                await self.store.update(r["id"], status=status)
            elif r["status"] == "running":
                await self.store.update(r["id"], status="failed", error="interrupted by restart; resubmit")

    # -- queries ----------------------------------------------------------
    async def get(self, run_id: str) -> dict:
        r = await self.store.get(run_id)
        if r is None:
            raise RunNotFound(run_id)
        return self._view(r)

    async def list(self, status: str | None = None) -> list[dict]:
        return [self._view(r) for r in await self.store.list(status)]

    async def outbox(self) -> list[dict]:
        return await self.store.outbox()

    @staticmethod
    def _view(r: dict) -> dict:
        r = dict(r)
        r["proposal"] = TriageResult.model_validate_json(r.pop("proposal_json")) if r["proposal_json"] else None
        r.pop("proposal_json", None)
        r.pop("email_json", None)
        return r
