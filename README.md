[![ci](https://github.com/Kastureema/email-triage-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Kastureema/email-triage-agent/actions/workflows/ci.yml)

# Email Triage Agent (FastAPI + LangGraph, with human approval)

A backend service that triages email with LLM agents and **never acts without a human decision**.
A small LangGraph workflow runs two tool-calling agents (triage, then drafting) joined by a deterministic policy gate,
then **pauses** for a reviewer. The paused workflow is stored in SQLite, so it survives restarts. A reviewer approves, edits
or rejects over HTTP, and only then does the side effect run.

Models are swappable by config: Ollama, DeepSeek, OpenAI or any OpenAI-compatible host. There is also an offline **mock**
model: a scripted stand-in, not intelligence.

> **A learning project.** I built this to understand how tool-calling agents are orchestrated, how a human-approval step works,
> and how output quality is measured. The send is simulated (approved actions go to an `outbox` table; no Gmail/SMTP), the eval
> set is 50 synthetic emails, and reviewer authentication is a plain API key (see Security). Treat the results as a way to
> compare changes, not as production numbers.

## Architecture

```mermaid
flowchart TD
    C[Reviewer / client] -->|POST /api/runs| API[FastAPI]
    API --> SVC[TriageService]
    SVC --> G
    subgraph G[LangGraph workflow, checkpointed in SQLite]
      direction TB
      T[triage<br/>agent: lookup_thread_history, submit_triage] --> GATE{gate: plain code<br/>high-stakes AND low confidence?}
      GATE -->|no| D[drafting<br/>agent: check_calendar, submit_action]
      GATE -->|yes: no model call| R[review: delegate to a human]
      D -->|agent failed| R
      D --> F[finalize: build the proposal]
      R --> F
      F --> A[[approval: interrupt, the run PAUSES here]]
      A -->|approve / edit| X[execute: write to outbox]
      A -->|reject| E((end: nothing sent))
      X --> E
    end
    SVC <--> DB[(SQLite: runs, outbox, checkpoints)]
    C -->|POST /api/runs/id/decision| API
    API -->|resume with the decision| G
    T -.-> LLM[(LLM: Ollama / DeepSeek / OpenAI / mock)]
    D -.-> LLM
```
The same diagram generated from the real graph: [docs/graph.md](docs/graph.md).

A step-by-step Swagger walkthrough with real requests and responses: [docs/approval-flow.md](docs/approval-flow.md).

**How it is built.** `app/graph/workflow.py` is the whole workflow: six nodes and a few edges. The two *agent* nodes each run a LangChain
`create_agent` with its own prompt and tools plus a terminal `submit_*` tool whose validated arguments are the structured output
(`app/agent/subagents.py`). Everything that decides *routing* is code in the graph, not a model.

**Design rules, each enforced by a test:**
- **Models decide, code enforces.** The gate is a conditional edge calling plain code, so a model can't skip it. Low-confidence
  high-stakes emails never reach the drafting model; a human gets them.
- **Least privilege.** The triage agent can research but not draft; the drafting agent can check the calendar but not look up history.
- **Nothing happens before the human.** `execute` is the only side effect and sits after the `approval` interrupt. It is its own node
  because a resumed node re-runs from its top, so a side effect next to `interrupt()` could run twice.
- **One decision per run.** Claiming a run is an atomic `UPDATE ... WHERE status='pending_approval'`; the `outbox` primary key makes the send idempotent.
- **A human edit replaces the model's action.** Edits are validated before the workflow resumes; a bad edit leaves the run waiting.
- **The approver is the key, not the request.** `reviewer` is taken from the `X-API-Key` header; a reviewer name in the body is refused.
- **Weak models are handled, not trusted.** Invalid tool arguments go back to the model with the exact reason. Prose answers and broken
  tool JSON get two nudges, then the run fails loudly. If only the drafting agent fails, the email degrades to a human instead of failing.
- **Crash recovery.** On startup, runs left half-way are reconciled against the checkpoint.

## Screenshots

**Swagger UI**

![Swagger UI](docs/images/swagger-overview.png)

**A run waiting for approval.** The mock first read this as a scheduling request, found an open escalation in the sender's history, and relabelled it urgent.

![Pending approval](docs/images/pending-approval.png)

**After approval: status `executed`**

![Approved](docs/images/approved.png)

**The simulated send, written to the outbox**

![Outbox](docs/images/outbox.png)

**Eval run on Llama 3.1 8B: headline metrics**

![Eval summary](docs/images/eval-summary.png)

**Eval run on Llama 3.1 8B: per-class results, confusion matrix and misclassified emails**

![Eval details](docs/images/eval-details.png)

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/runs` | Triage an email. Returns the proposal with `status: pending_approval`. Nothing is sent. |
| `GET /api/runs?status=pending_approval` | The review queue |
| `GET /api/runs/{id}` | One run: status, proposal, decision |
| `POST /api/runs/{id}/decision` | `{"decision": "approve"\|"edit"\|"reject", "comment": "", "action": {...}}` (`action` required for `edit`). The reviewer is taken from your API key. 401 without a valid key, 409 if already decided, 422 if invalid |
| `GET /api/outbox` | What has actually been "sent" (simulated) |
| `POST /api/triage`, `/api/triage/batch` | Same agents and gate, no approval step and no side effects (used by the eval) |
| `GET /health` | Liveness |

Every endpoint except `/health` and `/api/emails` needs an `X-API-Key` header.

```bash
curl -s -XPOST localhost:8000/api/runs -H "X-API-Key: $KEY" -H 'content-type: application/json' -d @email.json
curl -s -XPOST localhost:8000/api/runs/<id>/decision -H "X-API-Key: $KEY" -H 'content-type: application/json' \
     -d '{"decision":"approve"}'
```
The first call returns `{"id": "...", "status": "pending_approval", ...}`; example bodies are in [docs/approval-flow.md](docs/approval-flow.md).
States: `running` → `pending_approval` → (`deciding`) → `executed` | `rejected`; `failed` if the model backend errored.

## Which file does what

| File | Role |
|---|---|
| `app/graph/workflow.py` | **The core.** The LangGraph workflow: triage → gate → drafting/review → finalize → approval (interrupt) → execute |
| `app/agent/subagents.py` | `run_subagent`: an agent = `create_agent` + its tools + a terminal `submit_*` tool; stop and nudge middleware |
| `app/agent/prompts.py`, `policy.py` | The two system prompts; the deterministic gate rule (no model calls) |
| `app/tools/builtin.py` | Tools (`lookup_thread_history`, `check_calendar`) and structured outputs (`SubmitTriageArgs`, `ActionArgs`) |
| `app/workflow/service.py` | `TriageService`: submit / decide / crash recovery; opens the SQLite checkpointer |
| `app/workflow/store.py` | SQLite tables `runs` and `outbox`; atomic claim; idempotent send |
| `app/main.py` | FastAPI app and endpoints |
| `app/auth.py` | API-key authentication: the reviewer's identity comes from `X-API-Key` (`REVIEWER_KEYS` in `.env`) |
| `app/llm/factory.py` | **Only** place provider differences live (Ollama / DeepSeek / OpenAI / mock) |
| `app/llm/mock_client.py`, `chat_adapter.py` | Offline scripted model, and the adapter that lets it and test doubles act as LangChain chat models |
| `app/config.py`, `schemas.py`, `data.py` | Settings, Pydantic models, sample inbox |
| `app/cli.py`, `app/check_model.py` | Run the inbox in the terminal with a trace (`--mermaid` draws the graph); "does my model support tool calling?" probe |
| `evals/` | `dataset.jsonl` (50 labeled emails), `build_dataset.py` (its source), `metrics.py` (incl. the gate), `run.py` |
| `Makefile` | `make test`, `make eval` (the regression gate) |
| `tests/` | See *Testing* |

## Run locally

Requires Python 3.11 or newer (CI tests 3.11 and 3.12).

```bash
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
cp .env.example .env                 # default: offline mock model

python3 -m pytest -q                  # no network needed (also: make test)
python3 -m app.cli                    # watch every tool call
python3 -m uvicorn app.main:app --reload    # http://localhost:8000/docs
```

The API needs a reviewer key. Generate one, add `REVIEWER_KEYS=yourname:<key>` to `.env`, and restart the server (`--reload` does not watch `.env`):

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

In Swagger, click **Authorize** and paste the key. Without any configured key, protected endpoints return `503`.

## Using a real model (no OpenAI required)

All providers speak the OpenAI chat protocol, so switching is configuration only.

**Ollama (local, free)**
```bash
ollama pull llama3.1                 # any model whose Ollama page lists the "tools" capability
# in .env:  LLM_PROVIDER=ollama   LLM_MODEL=llama3.1
python3 -m app.check_model            # PASS = it can do tool calling; then:
python3 -m app.cli
```
**DeepSeek (hosted)**
```bash
# .env:  LLM_PROVIDER=deepseek   DEEPSEEK_API_KEY=...   (LLM_MODEL defaults to deepseek-chat)
python3 -m app.check_model && python3 -m app.cli
```
Run `check_model` first: it separates "this model can't call tools" from bugs in the app. Small local models vary a lot at tool calling;
the eval measures it.

## Testing

```bash
python3 -m pytest -q
python3 -m pytest -q tests/test_graph.py -v
```
| Test file | What it proves |
|---|---|
| `test_graph.py` | Graph topology (execute only reachable via approval); per-agent toolsets; both agents' results combined and traced; the gate skips drafting; drafting failure degrades to a human; nudging; invalid tool args returned with the reason; approve / reject / edit; restart; stateless mode |
| `test_approval.py` | Nothing sent before a decision; approve / reject / edit; 409 on double decision; 5 concurrent decisions → exactly 1 send; survives restart; crash recovery; failed model → `failed`; HTTP codes |
| `test_wire_format.py` | Real `ChatOpenAI` ↔ fake OpenAI-compatible server: tool schemas out, tool results back, malformed JSON recovery |
| `test_evals.py` | Dataset valid and in sync with its generator; metric math; the gate (boundaries, each dimension, NaN latency); runner exit codes 0/1/2 |
| `test_auth.py` | Missing or wrong key → 401; no configured keys → 503; `/health` and `/api/emails` stay open; the reviewer comes from the key and a reviewer in the body is refused |
| `test_action_validation.py` | Placeholder drafts (tool names, `[brackets]`, `TBD`) are rejected; a schedule needs a concrete date and slot; the triage prompt requires the lookup |
| `test_providers.py`, `test_api.py` | Provider config and error messages; stateless endpoints |

I checked that the tests can fail by breaking each safeguard on purpose (the gate, the approval branch, the human edit, nudging,
drafting-failure handling, the atomic claim); each made a test fail.

**Honest limits:** the scripted mock is not a model, and no automated test calls a live Ollama/DeepSeek/OpenAI (the eval below was run by hand against Ollama). Wire-format tests show requests
are valid for the protocol they all speak; they can't show how well a particular model chooses tools.

## Evaluation

`evals/dataset.jsonl` holds 50 synthetic emails with a label (urgent 14, schedule 11, delegate 9, informational 9, spam 7), the
expected action, whether the sender's open escalation makes a lookup necessary, and tags (3 are prompt-injection attempts).
Labels follow [evals/README.md](evals/README.md). Edit `evals/build_dataset.py`, not the `.jsonl`.

```bash
python3 -m evals.run                    # uses your .env provider; saves evals/results/*.json
python3 -m evals.run --limit 10         # smoke run
```
Reports classification accuracy (errors count as wrong), per-class precision/recall and a confusion matrix, action accuracy on
emails not routed to a human, human-review rate, tool recall / false-call rate, injection resistance, and latency p50/p95
(nearest-rank; wall time per email across all LLM calls; keep `--concurrency 1`, the default, for clean latency).

### Regression gate

The eval doubles as a gate for model and prompt changes: it exits non-zero when a threshold is missed.

```bash
make eval                                # accuracy and p95 gate (MIN_ACCURACY 0.70, MAX_P95 150s); uses the model in .env
make eval MIN_ACCURACY=0.75 MAX_P95=120  # override the thresholds
python3 -m evals.run --min-accuracy 0.70 --max-p95 150 --max-errors 1   # same thing, without make
```
Exit codes: `0` passed (or no thresholds given), `1` gate failed, `2` refused (gating on the mock provider is meaningless;
`--allow-mock` exists only to test the gate itself). The defaults (0.70 accuracy, 150s p95) sit a little below the first real run on Llama 3.1 8B (see Results); LLM output varies run to run, so re-measure when you change model or hardware. CI does not run the gate because CI has no model; it runs on your machine against Ollama (or a hosted model).

### Results (Llama 3.1 8B via Ollama, local MacBook Air, two rounds)

Latest run (round 2): Llama 3.1 8B via Ollama on a MacBook Air, 50 synthetic emails, one run.
**82% accuracy** (round 1: 76%), p95 latency 96s, delegate recall 78% (round 1: 11%).
Tool recall is still 0%: the model ignores the history-lookup tool even when the prompt requires it.

The emails are synthetic and labelled by one person, so these numbers compare changes rather than
measure real-inbox accuracy. LLM output varies between runs; each round is a single run.
Per-class numbers, what changed between rounds and the findings are in
[docs/eval-results.md](docs/eval-results.md).

`LLM_PROVIDER=mock` prints a warning banner: the mock is keyword-scripted, so its numbers only prove the harness works.

## How it was built

1. Built the workflow against a scripted mock model, so the logic could be tested offline.
2. Added the approval pause, SQLite checkpoints and the outbox, and walked the flow by hand in Swagger ([docs/approval-flow.md](docs/approval-flow.md)).
3. Wrote a 50-email eval set and ran it on a real local model (Llama 3.1 8B): 76% accuracy.
4. Read the failures (the lookup tool never used, delegate emails missed, drafts failing), changed the prompts and added output checks, and re-ran: 82%.
5. The lookup instruction was still ignored. The next fix is to run the lookup in code, which is not built.
6. Added API-key authentication so the approver's identity comes from the key, and checked it with seven requests ([docs/approval-flow.md](docs/approval-flow.md), section 10).

Numbers and findings: [docs/eval-results.md](docs/eval-results.md).

## Not done
An MCP server for the tools (future scope), a check that ties allowed actions to the label, a code-run history lookup, real Gmail/SMTP send, Postgres, a review UI. A Dockerfile and compose file are in the repo and CI builds the image, but I have not run the container myself.

## Security notes
- Never commit `.env`; rotate any key that was ever committed.
- Email bodies are untrusted input reaching models that have tools. Prompts treat them as data, the tool surface is small, and every
  action sits behind human approval. This lowers risk; it does not make prompt injection impossible.
- Reviewers authenticate with an API key (`REVIEWER_KEYS`); the approver recorded in the outbox comes from the key, not the request. Keys are plain text in `.env` and there are no roles, so do not expose this publicly.
- **Changing a key:** keys are read at startup. To rotate, add the new key next to the old one (`alice:<old>,alice:<new>`), restart, switch clients over, then remove the old key and restart. In production I would keep keys in a secrets manager, store hashes, reload without a restart, and use SSO instead of shared keys.
