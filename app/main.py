from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from functools import lru_cache

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict

from .agent.subagents import AgentError
from .auth import current_reviewer, get_reviewer_keys
from .graph.workflow import TriageGraph
from .config import get_settings
from .data import SAMPLE_EMAILS
from .llm.factory import build_chat_model
from .schemas import Email, ProposedAction, TriageResult
from .workflow.service import Decision, RunConflict, RunNotFound, TriageService

logging.basicConfig(level=logging.INFO)
settings = get_settings()

@asynccontextmanager
async def lifespan(app: FastAPI):
    if not get_reviewer_keys():
        logging.getLogger(__name__).warning("REVIEWER_KEYS is empty: protected endpoints will answer 503 until you set it")
    app.state.service = await TriageService.open(settings, build_chat_model(settings))
    yield
    await app.state.service.close()


app = FastAPI(title="Email Triage Agent", version="0.6.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)


@lru_cache
def get_orchestrator() -> TriageGraph:
    """Stateless triage (no approval step) for /api/triage. The approval API uses TriageService instead."""
    return TriageGraph(build_chat_model(settings), settings)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "llm_provider": settings.llm_provider}


@app.get("/api/emails", response_model=list[Email])
def list_emails() -> list[Email]:
    return SAMPLE_EMAILS


@app.post("/api/triage", response_model=TriageResult, dependencies=[Depends(current_reviewer)])
async def triage(email: Email, orch=Depends(get_orchestrator)) -> TriageResult:
    try:
        return await orch.triage(email)
    except AgentError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:  # model backend down, bad key, timeout...
        logging.getLogger(__name__).exception("triage failed")
        raise HTTPException(status_code=502, detail=f"LLM backend error: {type(e).__name__}: {e}")


class BatchRequest(BaseModel):
    emails: list[Email] | None = None  # defaults to the sample inbox


class BatchItem(BaseModel):
    email_id: str
    result: TriageResult | None = None
    error: str | None = None


@app.post("/api/triage/batch", response_model=list[BatchItem], dependencies=[Depends(current_reviewer)])
async def triage_batch(req: BatchRequest, orch=Depends(get_orchestrator)) -> list[BatchItem]:
    emails = req.emails or SAMPLE_EMAILS
    gate = asyncio.Semaphore(3)  # bound concurrent LLM calls

    async def one(e: Email) -> BatchItem:
        async with gate:
            try:
                return BatchItem(email_id=e.id, result=await orch.triage(e))
            except Exception as err:  # one bad email must not sink the batch
                return BatchItem(email_id=e.id, error=f"{type(err).__name__}: {err}")

    return await asyncio.gather(*(one(e) for e in emails))


# --- Human-approval workflow (state in SQLite) -------------------------------
def get_service(request: Request) -> TriageService:
    return request.app.state.service


class RunView(BaseModel):
    id: str
    email_id: str
    status: str
    proposal: TriageResult | None = None
    decision: str | None = None
    reviewer: str | None = None
    comment: str | None = None
    error: str | None = None
    created_at: str
    updated_at: str


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a client-supplied "reviewer" is refused: identity comes from the API key

    decision: str  # approve | edit | reject
    comment: str = ""
    action: ProposedAction | None = None


@app.post("/api/runs", response_model=RunView, status_code=201, dependencies=[Depends(current_reviewer)])
async def create_run(email: Email, svc: TriageService = Depends(get_service)):
    """Triage an email; the proposal then WAITS for POST /api/runs/{id}/decision. Nothing is sent yet."""
    return await svc.submit(email)


@app.get("/api/runs", response_model=list[RunView], dependencies=[Depends(current_reviewer)])
async def list_runs(status: str | None = None, svc: TriageService = Depends(get_service)):
    return await svc.list(status)


@app.get("/api/runs/{run_id}", response_model=RunView, dependencies=[Depends(current_reviewer)])
async def get_run(run_id: str, svc: TriageService = Depends(get_service)):
    try:
        return await svc.get(run_id)
    except RunNotFound:
        raise HTTPException(404, "run not found")


@app.post("/api/runs/{run_id}/decision", response_model=RunView)
async def decide(run_id: str, req: DecisionRequest, reviewer: str = Depends(current_reviewer),
                 svc: TriageService = Depends(get_service)):
    """The reviewer is whoever owns the X-API-Key, not anything in the body."""
    try:
        return await svc.decide(run_id, Decision(**req.model_dump(), reviewer=reviewer))
    except RunNotFound:
        raise HTTPException(404, "run not found")
    except RunConflict as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/outbox", dependencies=[Depends(current_reviewer)])
async def outbox(svc: TriageService = Depends(get_service)):
    """What has actually been 'sent' (simulated). Only approved/edited runs ever appear here."""
    return await svc.outbox()
