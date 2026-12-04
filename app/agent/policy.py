"""Deterministic rules. Nothing in here calls a model: 'models decide, code enforces'."""

from __future__ import annotations

from ..config import Settings
from ..tools.builtin import SubmitTriageArgs

HIGH_STAKES = {"urgent", "delegate"}


def needs_human_review(decision: SubmitTriageArgs, settings: Settings) -> bool:
    """High-stakes + low-confidence: no auto-drafting, and the proposal cannot be approved as-is."""
    return decision.classification in HIGH_STAKES and decision.confidence < settings.review_confidence_threshold


def low_confidence_note(decision: SubmitTriageArgs) -> str:
    return (
        f"Low-confidence {decision.classification} classification "
        f"({round(decision.confidence * 100)}%); not auto-drafting, routed to a human."
    )
