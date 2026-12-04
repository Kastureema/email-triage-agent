from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

Classification = Literal["urgent", "schedule", "delegate", "informational", "spam"]


class Email(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    sender: str = Field(alias="from")  # `from` is a Python keyword
    to: list[str]
    subject: str
    body: str
    date: datetime
    attachments: list[str] = []


# --- What the system proposes to do (discriminated union on `type`) ---------
class ReplyAction(BaseModel):
    type: Literal["reply"] = "reply"
    draft: str


class ScheduleAction(BaseModel):
    type: Literal["schedule"] = "schedule"
    time_suggestion: str


class DelegateAction(BaseModel):
    type: Literal["delegate"] = "delegate"
    assignee: str
    note: str


class ArchiveAction(BaseModel):
    type: Literal["archive"] = "archive"


class IgnoreAction(BaseModel):
    type: Literal["ignore"] = "ignore"


ProposedAction = Annotated[
    Union[ReplyAction, ScheduleAction, DelegateAction, ArchiveAction, IgnoreAction],
    Field(discriminator="type"),
]


# --- Observability: every tool call an agent makes is recorded --------------
class TraceStep(BaseModel):
    agent: str
    step: int
    kind: Literal["tool_call", "nudge"]
    tool: str | None = None
    arguments: dict[str, Any] | None = None
    result: Any | None = None
    ok: bool | None = None


class TriageResult(BaseModel):
    email_id: str
    summary: str
    classification: Classification
    confidence: float
    proposed_action: ProposedAction
    reasoning: str
    research_invoked: bool  # did the triage agent choose to call a lookup tool?
    override_applied: bool  # did evidence change its first-impression label?
    needs_human_review: bool  # did the policy gate route this to a human?
    trace: list[TraceStep] = []
