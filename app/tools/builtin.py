"""Tools and structured outputs. Everything is mocked so the project runs offline.

Least privilege: the triage agent gets `lookup_thread_history` and the drafting agent gets `check_calendar`.
Neither can send anything: the only side effect is the `execute` node, after human approval.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field

from ..schemas import (
    ArchiveAction,
    Classification,
    DelegateAction,
    IgnoreAction,
    ProposedAction,
    ReplyAction,
    ScheduleAction,
)

# ----------------------------------------------------------------- research
_THREAD_HISTORY = {
    "ceo@startup.com": {"open_escalation": True, "prior_thread_count": 2},
    "cfo@startup.com": {"open_escalation": True, "prior_thread_count": 4},
    "vp.sales@bigco.com": {"open_escalation": True, "prior_thread_count": 5},
}


class LookupThreadHistoryArgs(BaseModel):
    sender: str = Field(description="Exact sender email address, e.g. ceo@startup.com")


def lookup_thread_history(args: LookupThreadHistoryArgs) -> dict:
    return _THREAD_HISTORY.get(args.sender, {"open_escalation": False, "prior_thread_count": 0})


# ----------------------------------------------------------------- calendar
class CheckCalendarArgs(BaseModel):
    date: dt.date = Field(description="Day to check, ISO format YYYY-MM-DD")


def check_calendar(args: CheckCalendarArgs) -> dict:
    if args.date.weekday() >= 5:
        return {"date": args.date.isoformat(), "free_slots": []}  # weekend: nothing free
    return {"date": args.date.isoformat(), "free_slots": ["10:00-10:30", "14:00-15:00"]}


# ---------------------------------------------- terminal: triage submission
class SubmitTriageArgs(BaseModel):
    summary: str = Field(description="One or two sentence summary of the email")
    classification: Classification
    confidence: float = Field(ge=0, le=1, description="Honest probability the classification is right")
    reasoning: str = Field(description="Brief justification, including any evidence from tools")
    initial_classification: Classification | None = Field(
        default=None,
        description="Your first-impression label, only if evidence from a tool changed your mind",
    )
    research_notes: str | None = Field(
        default=None, description="Facts learned from tools that a drafting colleague should know"
    )


# ---------------------------------------------- action (drafting output AND the gated final call)
class ActionArgs(BaseModel):
    action_type: Literal["reply", "schedule", "delegate", "archive", "ignore"]
    draft: str | None = Field(default=None, description="Reply text. Required when action_type=reply")
    time_suggestion: str | None = Field(
        default=None, description="Concrete date + slot. Required when action_type=schedule"
    )
    assignee: str | None = Field(default=None, description="Required when action_type=delegate")
    note: str | None = Field(default=None, description="Required when action_type=delegate")
    rationale: str = Field(default="", description="One sentence on why this action fits")

    def check(self) -> "ActionArgs":
        """Cross-field rule: each action type needs its own fields. Raises ValueError with a message the model can act on.

        (A pydantic model_validator would be neater, but LangGraph shows the model only field-level errors, so a
        cross-field failure would reach it with a blank reason. Calling this inside the tool gives a clear message.)"""
        need = {"reply": ["draft"], "schedule": ["time_suggestion"], "delegate": ["assignee", "note"]}.get(
            self.action_type, []
        )
        missing = [f for f in need if not getattr(self, f)]
        if missing:
            raise ValueError(f"action_type={self.action_type!r} requires: {', '.join(missing)}")
        return self

    def to_action(self) -> ProposedAction:
        t = self.action_type
        if t == "reply":
            return ReplyAction(draft=self.draft or "")
        if t == "schedule":
            return ScheduleAction(time_suggestion=self.time_suggestion or "")
        if t == "delegate":
            return DelegateAction(assignee=self.assignee or "", note=self.note or "")
        return ArchiveAction() if t == "archive" else IgnoreAction()


def action_to_args(action: ProposedAction, rationale: str = "") -> dict:
    """ProposedAction -> the flat args dict of ActionArgs (used when a human edits the action)."""
    return {"action_type": action.type, "rationale": rationale, **{k: v for k, v in action.model_dump().items() if k != "type"}}
