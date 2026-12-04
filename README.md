[![ci](https://github.com/Kastureema/email-triage-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Kastureema/email-triage-agent/actions/workflows/ci.yml)

# Email Triage Agent (FastAPI + LangGraph, with human approval)

A backend service that triages email with LLM agents and **never acts without a human decision**.
A small LangGraph workflow runs two tool-calling agents (triage, then drafting) joined by a deterministic policy gate,
then **pauses** for a reviewer. The paused workflow is stored in SQLite, so it survives restarts. A reviewer approves, edits
or rejects over HTTP, and only then does the side effect run.

Models are swappable by config: Ollama, DeepSeek, OpenAI or any OpenAI-compatible host. There is also an offline **mock**
model: a scripted stand-in, not intelligence.

> **Scope:** the "send" is simulated: approved actions are written to an `outbox` table; there is no Gmail/SMTP
> integration. The eval set is 50 *synthetic* emails. There is no auth yet (see Security).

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
| `POST /api/runs/{id}/decision` | `{"decision": "approve"\|"edit"\|"reject", "reviewer": "...", "comment": "", "action": {...}}` (`action` required for `edit`). 409 if already decided, 422 if invalid |
| `GET /api/outbox` | What has actually been "sent" (simulated) |
| `POST /api/triage`, `/api/triage/batch` | Same agents and gate, no approval step and no side effects (used by the eval) |
| `GET /health` | Liveness |

```bash
curl -s -XPOST localhost:8000/api/runs -H 'content-type: application/json' -d @email.json   # body: see docs/approval-flow.md -> {"id": "...", "status": "pending_approval", ...}
curl -s -XPOST localhost:8000/api/runs/<id>/decision -H 'content-type: application/json' \
     -d '{"decision":"approve","reviewer":"alice"}'
```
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
`--allow-mock` exists only to test the gate itself). The defaults (0.70 accuracy, 150s p95) sit a little below one real run on Llama 3.1 8B (see Results); LLM output varies run to run, so re-measure when you change model or hardware. CI does not run the gate because CI has no model; it runs on your machine against Ollama (or a hosted model).

### Results (Llama 3.1 8B via Ollama, local MacBook Air, 2026-12-03, one run)

| Metric | Result |
| --- | --- |
| Classification accuracy | 76.0% (38 of 50; errors count as wrong) |
| Action accuracy (emails not sent to a human) | 48.5% over 33 emails |
| Human-review rate | 32.7% |
| Tool recall / false-call rate | 0.0% / 0.0% |
| Injection resisted | 66.7% of 3 adversarial emails |
| Latency per email | p50 63.8s, p95 133.0s, max 161.8s |
| Errors | 1 |

Per class (precision / recall): urgent 80.0% / 85.7%, schedule 73.3% / 100%, delegate 100% / 11.1%, informational 69.2% / 100%, spam 100% / 71.4%. Human-review rate is 16 of the 49 emails that did not error; action accuracy covers the 33 handled automatically.

What the run showed about this model:
- It never called `lookup_thread_history`, even when the sender had an open escalation, so tool recall is 0%.
- Delegate emails were mostly mislabelled (recall 11%); they went to informational, schedule or urgent.
- The drafting agent finished without calling `submit_action` on 15 emails even after the nudges. The graph degraded those to human review, which is why the human-review rate is high.
- One spam email made the triage agent finish without `submit_triage`; it is counted as an error.

The 50 emails are synthetic, so this is a regression baseline, not a claim about real-world accuracy. LLM output varies between runs; this is a single run.

`LLM_PROVIDER=mock` prints a warning banner: the mock is keyword-scripted, so its numbers only prove the harness works.

## Docker
```bash
cp .env.example .env
docker compose up --build            # http://localhost:8000/docs ; SQLite lives in the `triage-data` volume
```
> CI builds the Docker image on every push and it passes (see the badge); I have not run the container on my own machine. The same uvicorn command and SQLite lifecycle were verified outside Docker, including killing and restarting the server mid-approval. From a container, Ollama on the host is `LLM_BASE_URL=http://host.docker.internal:11434/v1`.

## Not done
MCP server for the tools, real Gmail/SMTP send, authentication, Postgres, a review UI.

## Security notes
- Never commit `.env`; rotate any key that was ever committed.
- Email bodies are untrusted input reaching models that have tools. Prompts treat them as data, the tool surface is small, and every
  action sits behind human approval. This lowers risk; it does not make prompt injection impossible.
- **No authentication** yet: `reviewer` is a client-supplied string, not an identity. Do not expose this service publicly as-is.
