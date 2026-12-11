import pytest

from app.agent import prompts
from app.tools.builtin import ActionArgs


def args(**kw):
    return ActionArgs(**{"action_type": "reply", "draft": "On it.", **kw})


@pytest.mark.parametrize("draft", [
    "Call check_calendar first to find a time",
    "Please run lookup_thread_history for this sender",
    "Hi [Your Name], thanks for writing",
    "Hi {{first_name}}",
    "TBD",
    "<insert reply here>",
])
def test_placeholder_drafts_are_rejected(draft):
    with pytest.raises(ValueError, match="placeholder"):
        args(draft=draft).check()


@pytest.mark.parametrize("draft", ["On it.", "Thanks for flagging. I can talk today at 3pm. Does that work?"])
def test_real_drafts_pass(draft):
    assert args(draft=draft).check()


def test_schedule_needs_a_concrete_date_and_slot():
    with pytest.raises(ValueError, match="concrete date"):
        ActionArgs(action_type="schedule", time_suggestion="sometime next week").check()
    assert ActionArgs(action_type="schedule", time_suggestion="2026-03-10 14:00-15:00").check()


def test_placeholder_note_on_delegate_is_rejected():
    with pytest.raises(ValueError, match="note"):
        ActionArgs(action_type="delegate", assignee="it@company.com", note="[describe the issue]").check()


def test_missing_fields_message_is_unchanged():
    with pytest.raises(ValueError, match="requires: draft"):
        ActionArgs(action_type="reply").check()


def test_triage_prompt_requires_the_lookup_and_has_a_delegate_example():
    assert "lookup_thread_history ONCE" in prompts.TRIAGE
    assert "is delegate" in prompts.TRIAGE
