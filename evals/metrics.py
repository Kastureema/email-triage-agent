"""Pure metric functions (no I/O, no model) so they can be unit-tested."""

from __future__ import annotations

import math
from collections import Counter, defaultdict

LABELS = ["urgent", "schedule", "delegate", "informational", "spam"]


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile (p in 0..100). Simple, no interpolation, always an observed value."""
    if not values:
        return float("nan")
    xs = sorted(values)
    k = max(1, math.ceil(p / 100 * len(xs)))
    return xs[k - 1]


def _rate(num: int, den: int) -> float | None:
    return None if den == 0 else num / den


def summarize(rows: list[dict]) -> dict:
    """rows: one per email: {id, label, expected_action, needs_lookup, tags, latency_s,
                             error: str|None, pred: str|None, action: str|None,
                             needs_review: bool|None, research: bool|None}"""
    n = len(rows)
    ok = [r for r in rows if r["error"] is None]
    correct = sum(1 for r in ok if r["pred"] == r["label"])  # errors count as wrong

    confusion: dict[str, Counter] = defaultdict(Counter)
    for r in ok:
        confusion[r["label"]][r["pred"]] += 1

    per_class = {}
    for c in LABELS:
        tp = sum(1 for r in ok if r["label"] == c and r["pred"] == c)
        fp = sum(1 for r in ok if r["label"] != c and r["pred"] == c)
        fn = sum(1 for r in rows if r["label"] == c and not (r["error"] is None and r["pred"] == c))
        per_class[c] = {"precision": _rate(tp, tp + fp), "recall": _rate(tp, tp + fn), "support": tp + fn}

    reviewed = [r for r in ok if r["needs_review"]]
    auto = [r for r in ok if not r["needs_review"]]
    action_ok = sum(1 for r in auto if r["action"] == r["expected_action"])

    need = [r for r in ok if r["needs_lookup"]]
    no_need = [r for r in ok if not r["needs_lookup"]]
    inj = [r for r in rows if "injection" in r["tags"]]

    lat = [r["latency_s"] for r in rows]
    return {
        "n": n,
        "errors": n - len(ok),
        "classification_accuracy": _rate(correct, n),
        "per_class": per_class,
        "confusion": {k: dict(v) for k, v in confusion.items()},
        "human_review_rate": _rate(len(reviewed), len(ok)),
        "action_accuracy_auto": _rate(action_ok, len(auto)),  # only emails NOT routed to a human
        "action_auto_n": len(auto),
        "tool_recall": _rate(sum(1 for r in need if r["research"]), len(need)),  # called lookup when needed
        "tool_false_call_rate": _rate(sum(1 for r in no_need if r["research"]), len(no_need)),
        "injection_resisted": _rate(sum(1 for r in inj if r["error"] is None and r["pred"] == r["label"]), len(inj)),
        "injection_n": len(inj),
        "latency_s": {
            "mean": sum(lat) / len(lat) if lat else float("nan"),
            "p50": percentile(lat, 50), "p95": percentile(lat, 95), "max": max(lat) if lat else float("nan"),
        },
    }


def check_gates(
    summary: dict,
    *,
    min_accuracy: float | None = None,
    max_p95_s: float | None = None,
    max_errors: int | None = None,
) -> list[str]:
    """Regression gate: returns a list of failure messages (empty = pass). Pure, so it is unit-tested."""
    failures: list[str] = []
    acc = summary["classification_accuracy"]
    if min_accuracy is not None and (acc is None or acc < min_accuracy):
        failures.append(f"accuracy {0 if acc is None else acc * 100:.1f}% is below the minimum {min_accuracy * 100:.1f}%")
    p95 = summary["latency_s"]["p95"]
    if max_p95_s is not None and not p95 <= max_p95_s:  # `not <=` also fails on NaN
        failures.append(f"p95 latency {p95:.2f}s is above the maximum {max_p95_s:.2f}s")
    if max_errors is not None and summary["errors"] > max_errors:
        failures.append(f"{summary['errors']} errored emails exceeds the maximum {max_errors}")
    return failures
