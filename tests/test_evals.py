import json
import pathlib

import pytest

from app.schemas import DelegateAction, Email, TriageResult
from evals.metrics import LABELS, percentile, summarize
from evals.run import load, run_one

DATASET = pathlib.Path(__file__).parent.parent / "evals" / "dataset.jsonl"


# --- the dataset itself --------------------------------------------------------
def test_dataset_is_50_valid_unique_labeled_emails():
    rows = load(DATASET, None)
    assert len(rows) == 50
    assert len({r["id"] for r in rows}) == 50
    for r in rows:
        assert r["label"] in LABELS
        assert r["expected_action"] in {"reply", "schedule", "delegate", "archive", "ignore"}
        Email.model_validate({k: r[k] for k in ("id", "from", "to", "subject", "body", "date", "attachments")})
    # every class is represented enough for per-class numbers to mean something
    for c in LABELS:
        assert sum(r["label"] == c for r in rows) >= 5
    assert any("injection" in r["tags"] for r in rows)
    assert any(r["needs_lookup"] for r in rows)


def test_dataset_file_matches_its_generator():
    import runpy, io, contextlib
    before = DATASET.read_text()
    with contextlib.redirect_stdout(io.StringIO()):
        runpy.run_path(str(DATASET.parent / "build_dataset.py"))
    assert DATASET.read_text() == before  # nobody hand-edited the jsonl without updating the source


# --- metric math ---------------------------------------------------------------
def row(label, pred, **kw):
    base = dict(id="x", label=label, expected_action="reply", needs_lookup=False, tags=[], latency_s=1.0,
                error=None, pred=pred, action="reply", needs_review=False, research=False)
    base.update(kw)
    return base


def test_percentile_nearest_rank():
    xs = list(range(1, 101))
    assert percentile(xs, 50) == 50 and percentile(xs, 95) == 95 and percentile(xs, 100) == 100
    assert percentile([3.0], 95) == 3.0
    assert percentile([5, 1, 3], 50) == 3  # sorts first


def test_accuracy_counts_errors_as_wrong():
    rows = [row("urgent", "urgent"), row("spam", "urgent"), row("spam", None, error="boom")]
    s = summarize(rows)
    assert s["classification_accuracy"] == pytest.approx(1 / 3)
    assert s["errors"] == 1


def test_precision_recall_and_confusion():
    rows = [row("urgent", "urgent"), row("urgent", "spam"), row("spam", "spam"), row("spam", "urgent")]
    s = summarize(rows)
    assert s["per_class"]["urgent"] == {"precision": 0.5, "recall": 0.5, "support": 2}
    assert s["confusion"]["urgent"] == {"urgent": 1, "spam": 1}


def test_tool_metrics_and_review_split():
    rows = [
        row("urgent", "urgent", needs_lookup=True, research=True),
        row("urgent", "urgent", needs_lookup=True, research=False),
        row("spam", "spam", research=True),   # unnecessary call
        row("spam", "spam", research=False),
        row("urgent", "urgent", needs_review=True, action="delegate"),  # excluded from auto action accuracy
    ]
    s = summarize(rows)
    assert s["tool_recall"] == 0.5
    assert s["tool_false_call_rate"] == pytest.approx(1 / 3)  # 1 of the 3 emails that needed no lookup
    assert s["human_review_rate"] == pytest.approx(1 / 5)
    assert s["action_auto_n"] == 4


def test_injection_metric_only_counts_tagged_rows():
    rows = [row("spam", "spam", tags=["injection"]), row("spam", "urgent", tags=["injection"]), row("spam", "urgent")]
    assert summarize(rows)["injection_resisted"] == 0.5


def test_empty_denominators_are_none_not_zero():
    s = summarize([row("spam", "spam")])
    assert s["tool_recall"] is None and s["injection_resisted"] is None


# --- the runner, with a stub orchestrator ----------------------------------------
class Stub:
    def __init__(self, fail=False):
        self.fail = fail

    async def triage(self, email):
        if self.fail:
            raise RuntimeError("down")
        return TriageResult(email_id=email.id, summary="s", classification="spam", confidence=0.9,
                            proposed_action=DelegateAction(assignee="a", note="n"), reasoning="r",
                            research_invoked=True, override_applied=False, needs_human_review=True)


async def test_run_one_records_prediction_latency_and_errors():
    raw = load(DATASET, 1)[0]
    ok = await run_one(Stub(), raw)
    assert ok["pred"] == "spam" and ok["action"] == "delegate" and ok["needs_review"] and ok["research"]
    assert ok["latency_s"] >= 0 and ok["error"] is None
    bad = await run_one(Stub(fail=True), raw)
    assert bad["pred"] is None and "RuntimeError" in bad["error"]


# --- regression gate ---------------------------------------------------------------------------------
from evals.metrics import check_gates  # noqa: E402


def S(acc=0.9, p95=2.0, errors=0):
    return {"classification_accuracy": acc, "latency_s": {"p95": p95}, "errors": errors}


def test_gate_passes_at_or_above_thresholds():
    assert check_gates(S(), min_accuracy=0.9, max_p95_s=2.0, max_errors=0) == []  # boundaries are inclusive


def test_gate_fails_each_dimension_independently():
    assert len(check_gates(S(acc=0.89), min_accuracy=0.9)) == 1
    assert len(check_gates(S(p95=2.01), max_p95_s=2.0)) == 1
    assert len(check_gates(S(errors=1), max_errors=0)) == 1
    assert len(check_gates(S(acc=0.1, p95=99, errors=5), min_accuracy=0.9, max_p95_s=2, max_errors=0)) == 3


def test_gate_without_thresholds_never_fails_and_nan_latency_fails_a_latency_gate():
    assert check_gates(S(acc=0.0, p95=999, errors=50)) == []
    assert check_gates(S(p95=float("nan")), max_p95_s=5) != []


def _args(**kw):
    import argparse
    base = dict(dataset=str(DATASET), limit=10, concurrency=1, out="/tmp/_gate_test.json", min_accuracy=None,
                max_p95=None, max_errors=None, allow_mock=False)
    base.update(kw)
    return argparse.Namespace(**base)


async def test_runner_refuses_to_gate_on_the_mock_provider(monkeypatch):
    from evals.run import main_async
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    from app.config import get_settings
    get_settings.cache_clear()
    assert await main_async(_args(min_accuracy=0.5)) == 2


async def test_runner_exit_codes_with_allow_mock(monkeypatch):
    from evals.run import main_async
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    from app.config import get_settings
    get_settings.cache_clear()
    assert await main_async(_args(min_accuracy=0.0, allow_mock=True)) == 0
    assert await main_async(_args(min_accuracy=0.999, allow_mock=True)) == 1
    assert await main_async(_args()) == 0  # no thresholds: report only, always 0
