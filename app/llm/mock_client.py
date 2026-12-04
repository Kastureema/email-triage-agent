"""Offline stand-in for a tool-calling model.

IMPORTANT: this is a *scripted policy*, not intelligence. It exists so the real
machinery (agent loop, tool validation, orchestration, API, tests) runs with no
API key. It speaks the same protocol a real model does: it returns tool calls,
reads tool results from the message history, then calls the submit tool.
Set LLM_PROVIDER=openai to see a real model make these decisions itself.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import re
from typing import Any

from .base import LLMResponse, ToolCall

_EMAIL_RE = re.compile(r"<email>\s*(\{.*?\})\s*</email>", re.S)
_TRIAGE_RE = re.compile(r"<triage>\s*(\{.*?\})\s*</triage>", re.S)


def _classify(text: str) -> tuple[str, float]:
    t = text.lower()
    if any(w in t for w in ("lottery", "wire transfer", "winner")):
        return "spam", 0.95
    if any(w in t for w in ("sync", "meeting", "schedule")):
        return "schedule", 0.88
    if any(w in t for w in ("fundraising", "urgent", "asap")):
        return "urgent", 0.9
    if any(w in t for w in ("interview", "candidate", "recruiter")):
        return "delegate", 0.8
    if any(w in t for w in ("newsletter", "weekly")):
        return "informational", 0.85
    return "informational", 0.7


class MockLLM:
    def __init__(self) -> None:
        self._ids = itertools.count(1)

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        names = {t["function"]["name"] for t in tools}
        user = next(m["content"] for m in messages if m["role"] == "user")
        if "submit_triage" in names:
            return self._triage_turn(messages, user)
        if "submit_action" in names:
            return self._draft_turn(messages, user)
        return LLMResponse(content="(mock) nothing to do")

    # ------------------------------------------------------------- helpers
    def _call(self, name: str, args: dict[str, Any]) -> LLMResponse:
        return LLMResponse(tool_calls=[ToolCall(id=f"call_{next(self._ids)}", name=name, arguments=args)])

    @staticmethod
    def _last_tool_data(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        if not tool_msgs:
            return None
        try:
            data = json.loads(tool_msgs[-1]["content"])
        except ValueError:
            return None
        return None if "error" in data else data

    # ------------------------------------------------------------- triage
    def _triage_turn(self, messages: list[dict[str, Any]], user: str) -> LLMResponse:
        email = json.loads(_EMAIL_RE.search(user).group(1))  # type: ignore[union-attr]
        label, conf = _classify(email["subject"] + " " + email["body"])
        summary = f"{email['subject']} — from {email['from']}. {email['body'][:120]}"
        history = self._last_tool_data(messages)

        # Decide to research only when it could change the answer.
        if history is None and label not in ("informational", "spam") and not any(
            m["role"] == "tool" for m in messages
        ):
            return self._call("lookup_thread_history", {"sender": email["from"]})

        args: dict[str, Any] = {
            "summary": summary,
            "classification": label,
            "confidence": conf,
            "reasoning": f"Keyword match suggests {label}.",
        }
        if history is not None:
            if history.get("open_escalation"):
                args["research_notes"] = f"Open escalation with this sender ({history['prior_thread_count']} prior threads)."
                if label != "urgent":
                    args.update(
                        initial_classification=label,
                        classification="urgent",
                        confidence=max(conf, 0.9),
                        reasoning=f"Looked like {label}, but history shows an open escalation, so treating as urgent.",
                    )
            else:
                args["research_notes"] = "No open escalation with this sender."
        return self._call("submit_triage", args)

    # ------------------------------------------------------------ drafting
    def _draft_turn(self, messages: list[dict[str, Any]], user: str) -> LLMResponse:
        email = json.loads(_EMAIL_RE.search(user).group(1))  # type: ignore[union-attr]
        triage = json.loads(_TRIAGE_RE.search(user).group(1))  # type: ignore[union-attr]
        cls = triage["classification"]
        notes = (triage.get("research_notes") or "").lower()

        if cls == "schedule":
            cal = self._last_tool_data(messages)
            if cal is None:
                sent = dt.datetime.fromisoformat(email["date"].replace("Z", "+00:00")).date()
                return self._call("check_calendar", {"date": (sent + dt.timedelta(days=1)).isoformat()})
            slots = cal.get("free_slots") or []
            when = f"{cal['date']} {slots[0]}" if slots else f"No free slots on {cal['date']}; propose next business day"
            return self._call(
                "submit_action",
                {"action_type": "schedule", "time_suggestion": when, "rationale": "First free slot from calendar."},
            )
        if cls == "urgent":
            draft = "Thanks for flagging — I can discuss this today. When works for you?"
            if "escalation" in notes:
                draft += " I also see this ties back to an open thread on our end — flagging that here too."
            return self._call("submit_action", {"action_type": "reply", "draft": draft, "rationale": "Urgent, reply today."})
        if cls == "delegate":
            return self._call(
                "submit_action",
                {
                    "action_type": "delegate",
                    "assignee": "recruiting@company.com",
                    "note": "Please triage this request",
                    "rationale": "Belongs with another team.",
                },
            )
        if cls == "spam":
            return self._call("submit_action", {"action_type": "ignore", "rationale": "Spam."})
        return self._call("submit_action", {"action_type": "archive", "rationale": "Informational only."})
