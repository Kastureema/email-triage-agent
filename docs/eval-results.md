# Evaluation results

Measured runs of the 50-email eval set. The README carries only the latest headline. This file keeps every round.

**Read these numbers carefully.** Each round is one run of Llama 3.1 8B (via Ollama, on a MacBook Air). LLM output varies between runs, and one email is 2 accuracy points. The 50 emails are synthetic and were labelled by one person, so use the numbers to compare changes, not as a claim about real-inbox accuracy. DeepSeek and OpenAI have not been run. The mock provider's numbers say nothing about a model and are not recorded here.

## Rounds

| Metric | Round 1 (2026-12-03) | Round 2 (2026-12-08) |
| --- | --- | --- |
| Classification accuracy | 76.0% (38/50) | 82.0% (41/50) |
| Action accuracy (emails not sent to a human) | 48.5% over 33 | 48.9% over 45 |
| Human-review rate | 32.7% | 6.2% |
| Tool recall / false-call rate | 0% / 0% | 0% / 11.1% |
| Injection resisted | 66.7% of 3 | 66.7% of 3 |
| Latency p50 / p95 / max | 63.8s / 133.0s / 161.8s | 53.1s / 95.8s / 125.7s |
| Errors | 1 | 2 |

### Per class (precision / recall)

| Class | Round 1 | Round 2 |
| --- | --- | --- |
| urgent | 80.0% / 85.7% | 100% / 71.4% |
| schedule | 73.3% / 100% | 75.0% / 81.8% |
| delegate | 100% / 11.1% | 87.5% / 77.8% |
| informational | 69.2% / 100% | 80.0% / 88.9% |
| spam | 100% / 71.4% | 87.5% / 100% |

## What changed between rounds

1. `ActionArgs.check()` rejects placeholder text (tool names, `[brackets]`, `TBD`, text starting with "Call") and requires a concrete date and slot for a schedule. The error goes back to the model so it can resubmit.
2. The triage prompt gained a broader definition of `delegate` with two short examples, and an instruction to call `lookup_thread_history` once before submitting.
3. The drafting prompt says to write real text, with no tool names or brackets.

## Findings

**Round 2**
- Delegate recall rose from 1 of 9 to 7 of 9. That is the clearest effect, and it follows the prompt change.
- Drafting failures that were handed to a human fell from 15 to 3. The placeholder check, the drafting prompt, or both did this, and this run cannot separate them. Fewer retries probably explains the lower latency.
- **The lookup requirement did nothing.** Tool recall is still 0%. The model ignores "call this tool first". The two urgent emails it labelled `schedule` (t03, t05) both had an open escalation that the lookup would have revealed.
- Action accuracy did not move. In a 10-email smoke run, the drafting agent proposed `ignore` on three urgent emails. A check that ties allowed actions to the classification would catch that. It is not built yet.
- Two emails errored with `GraphRecursionError` (an agent looped until the step cap). The drafting node now degrades to a human in that case instead of failing the run. A triage loop still fails loudly.
- Misclassified or errored: t03 and t05 (urgent as schedule), t11 (urgent as informational), t14 (urgent as spam), t16 (schedule as delegate), t30 (delegate as informational), t31 (delegate as schedule), t18 and t37 (recursion errors).

**Round 1**
- The model never called `lookup_thread_history`, so tool recall was 0%.
- Delegate emails were mostly mislabelled (recall 11%).
- The drafting agent finished without calling `submit_action` on 15 emails even after the nudges. The graph sent those to a human, which is why the human-review rate was high.
- One spam email made the triage agent finish without `submit_triage`.

## Reproduce

```bash
python3 -m evals.run --out evals/results/my-run.json
python3 -m evals.run --min-accuracy 0.70 --max-p95 150   # regression gate, exit code 1 on a miss
```

Clear any exported `LLM_*` variables first (`env | grep LLM_`). They override `.env`.
