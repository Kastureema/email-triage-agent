"""Run the labeled emails through the real triage pipeline and report accuracy + latency.

    python -m evals.run                      # uses .env (LLM_PROVIDER / LLM_MODEL ...)
    python -m evals.run --limit 10           # quick smoke run
    python -m evals.run --concurrency 4      # faster, but latency then includes queueing on the provider
    python -m evals.run --min-accuracy 0.8 --max-p95 20   # regression gate: exit code 1 if either is missed

Emails run through the same two agents and gate the API uses (triage -> policy gate -> draft) minus the human
approval step, which needs no model. Latency = wall time for one email end to end (all LLM calls).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import time
from datetime import datetime, timezone

from app.config import get_settings
from app.graph.workflow import TriageGraph
from app.llm.factory import build_chat_model, resolve_provider
from app.schemas import Email

from .metrics import LABELS, check_gates, summarize

HERE = pathlib.Path(__file__).parent


def load(path: pathlib.Path, limit: int | None) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return rows[:limit] if limit else rows


async def run_one(orch, raw: dict) -> dict:
    email = Email.model_validate({k: raw[k] for k in ("id", "from", "to", "subject", "body", "date", "attachments")})
    t0 = time.perf_counter()
    row = {
        "id": raw["id"], "label": raw["label"], "expected_action": raw["expected_action"],
        "needs_lookup": raw["needs_lookup"], "tags": raw["tags"],
        "error": None, "pred": None, "action": None, "needs_review": None, "research": None,
    }
    try:
        r = await orch.triage(email)
        row.update(pred=r.classification, action=r.proposed_action.type,
                   needs_review=r.needs_human_review, research=r.research_invoked)
    except Exception as e:
        row["error"] = f"{type(e).__name__}: {e}"[:300]
    row["latency_s"] = time.perf_counter() - t0
    return row


def pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


def render(meta: dict, s: dict) -> str:
    L = [f"Provider: {meta['provider']}  Model: {meta['model']}  Emails: {s['n']}  Errors: {s['errors']}"]
    if meta["provider"] == "mock":
        L.append("!! MOCK provider: scripted keyword logic, NOT a model. These numbers only exercise the harness. !!")
    L += [
        "",
        f"Classification accuracy : {pct(s['classification_accuracy'])}  (errors counted as wrong)",
        f"Action accuracy (auto)  : {pct(s['action_accuracy_auto'])}  over {s['action_auto_n']} emails not sent to a human",
        f"Human-review rate       : {pct(s['human_review_rate'])}",
        f"Tool recall             : {pct(s['tool_recall'])}  (called lookup when sender had an open escalation)",
        f"Tool false-call rate    : {pct(s['tool_false_call_rate'])}  (called lookup when not needed)",
        f"Injection resisted      : {pct(s['injection_resisted'])}  of {s['injection_n']} adversarial emails",
        f"Latency  p50 {s['latency_s']['p50']:.2f}s   p95 {s['latency_s']['p95']:.2f}s   mean {s['latency_s']['mean']:.2f}s   max {s['latency_s']['max']:.2f}s",
        "",
        f"{'class':<14}{'precision':>10}{'recall':>9}{'support':>9}",
    ]
    for c in LABELS:
        m = s["per_class"][c]
        L.append(f"{c:<14}{pct(m['precision']):>10}{pct(m['recall']):>9}{m['support']:>9}")
    L += ["", "Confusion (rows = true label, cols = predicted):"]
    L.append(f"{'':<14}" + "".join(f"{c[:6]:>8}" for c in LABELS))
    for t in LABELS:
        L.append(f"{t:<14}" + "".join(f"{s['confusion'].get(t, {}).get(p, 0):>8}" for p in LABELS))
    return "\n".join(L)


async def main_async(args) -> int:
    """Returns the process exit code: 0 ok / gate passed, 1 gate failed, 2 misuse."""
    settings = get_settings()
    gated = any(v is not None for v in (args.min_accuracy, args.max_p95, args.max_errors))
    if gated and settings.llm_provider == "mock" and not args.allow_mock:
        print("Refusing to gate on the mock provider: its scores say nothing about a model. "
              "Use a real provider, or pass --allow-mock to test the gate itself.")
        return 2
    rows_in = load(pathlib.Path(args.dataset), args.limit)
    orch = TriageGraph(build_chat_model(settings), settings)  # stateless: no approval step
    sem = asyncio.Semaphore(args.concurrency)

    async def guarded(raw):
        async with sem:
            row = await run_one(orch, raw)
            print(f"  {row['id']} {row['label']:<13} -> {row['pred'] or 'ERROR':<13} {row['latency_s']:.1f}s", flush=True)
            return row

    t0 = time.perf_counter()
    rows = await asyncio.gather(*(guarded(r) for r in rows_in))
    summary = summarize(rows)
    meta = {
        "provider": settings.llm_provider,
        "model": "(scripted)" if settings.llm_provider == "mock" else resolve_provider(settings).model,
        "concurrency": args.concurrency,
        "total_wall_s": round(time.perf_counter() - t0, 1),
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": str(args.dataset),
    }
    print("\n" + render(meta, summary))
    out = pathlib.Path(args.out) if args.out else HERE / "results" / f"{meta['finished_at'].replace(':', '')}_{meta['provider']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meta": meta, "summary": summary, "rows": rows}, indent=2))
    print(f"\nSaved {out}")
    mistakes = [r for r in rows if r["error"] or r["pred"] != r["label"]]
    if mistakes:
        print("\nMisclassified / errored:")
        for r in mistakes:
            print(f"  {r['id']}: expected {r['label']}, got {r['pred'] or r['error']}")
    if gated:
        failures = check_gates(summary, min_accuracy=args.min_accuracy, max_p95_s=args.max_p95, max_errors=args.max_errors)
        print("\nREGRESSION GATE: " + ("PASSED" if not failures else "FAILED"))
        for f in failures:
            print(f"  - {f}")
        return 1 if failures else 0
    return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=str(HERE / "dataset.jsonl"))
    ap.add_argument("--min-accuracy", type=float, metavar="FRAC", help="gate: fail (exit 1) if accuracy is below this, e.g. 0.8")
    ap.add_argument("--max-p95", type=float, metavar="SECONDS", help="gate: fail if p95 latency is above this")
    ap.add_argument("--max-errors", type=int, metavar="N", help="gate: fail if more than N emails error out")
    ap.add_argument("--allow-mock", action="store_true", help="allow gating on the mock provider (only to test the gate)")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--out")
    raise SystemExit(asyncio.run(main_async(ap.parse_args())))


if __name__ == "__main__":
    main()
