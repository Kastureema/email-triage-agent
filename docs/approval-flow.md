# Approval flow walkthrough (Swagger)

This page shows what you see when you drive the approval flow by hand in Swagger UI (`http://localhost:8000/docs`). Every request and response below is real output from the running service on the **scripted mock model** (`LLM_PROVIDER=mock`), so the classifications are keyword-based. With a real model the wording and confidence values will differ; the flow and the response shapes stay the same.

Nothing is ever sent. An approved action is written to the simulated `outbox` table.

## 1. The flow

```
POST /api/runs                  -> status: pending_approval   (agents ran, the run is paused)
GET  /api/runs/{id}             -> inspect the proposal and the tool-call trace
POST /api/runs/{id}/decision    -> approve | edit | reject
        approve / edit          -> status: executed   (one row written to the outbox)
        reject                  -> status: rejected   (nothing written)
POST /api/runs/{id}/decision    -> 409  (one decision per run)
GET  /api/outbox                -> the simulated sends
```

Run statuses: `pending_approval`, `executed`, `rejected`, `failed`.

Every call except `/health` and `/api/emails` needs an `X-API-Key` header (section 2). The reviewer's identity comes from that key.

## 2. Start the server

```bash
source .venv/bin/activate
python -m uvicorn app.main:app --reload
```

Reviewers authenticate with an API key. Generate one and add it to `.env` as `REVIEWER_KEYS=<name>:<key>` (the name is the identity recorded as the approver):

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Restart the server after editing `.env`; `--reload` does not watch it. Then open `http://localhost:8000/docs`, click **Authorize** at the top right, and paste the key. Without it, every call below except `/api/emails` returns `401`.

For each call: expand the endpoint, click **Try it out**, paste the body, click **Execute**. The four sample emails below are also returned by `GET /api/emails`.

The responses in sections 3 to 7 were captured before authentication was added. Their shapes are unchanged; `reviewer` in a response is now the identity tied to the key.

## 3. Submit emails (`POST /api/runs`)

The four sample emails produce four different proposed actions.

### 3.1 Urgent email, reply proposed

Request body:

```json
{
  "id": "e1",
  "from": "ceo@startup.com",
  "to": [
    "you@company.com"
  ],
  "subject": "Quick sync about Q4 fundraising",
  "body": "Hi — can we have a 20-minute sync tomorrow to discuss the Q4 fundraising plan? Need to finalize the investor list and pitch deck. Best, CEO",
  "date": "2025-11-12T10:12:00Z",
  "attachments": []
}
```

Response `201`:

```json
{
  "id": "138c5fbd90da4f50a535b10fecfd42ab",
  "email_id": "e1",
  "status": "pending_approval",
  "proposal": {
    "email_id": "e1",
    "summary": "Quick sync about Q4 fundraising — from ceo@startup.com. Hi — can we have a 20-minute sync tomorrow to discuss the Q4 fundraising plan? Need to finalize the investor list and pi",
    "classification": "urgent",
    "confidence": 0.9,
    "proposed_action": {
      "type": "reply",
      "draft": "Thanks for flagging — I can discuss this today. When works for you? I also see this ties back to an open thread on our end — flagging that here too."
    },
    "reasoning": "Looked like schedule, but history shows an open escalation, so treating as urgent. | Drafting: Urgent, reply today.",
    "research_invoked": true,
    "override_applied": true,
    "needs_human_review": false,
    "trace": [
      {
        "agent": "triage",
        "step": 1,
        "kind": "tool_call",
        "tool": "lookup_thread_history",
        "arguments": {
          "sender": "ceo@startup.com"
        },
        "result": {
          "open_escalation": true,
          "prior_thread_count": 2
        },
        "ok": true
      }
    ]
  },
  "decision": null,
  "reviewer": null,
  "comment": null,
  "error": null,
  "created_at": "2026-12-03T21:22:21+00:00",
  "updated_at": "2026-12-03T21:22:22+00:00"
}
```

The mock first read this as `schedule`, called `lookup_thread_history` for the sender, found an open escalation, and changed the label to `urgent` (`override_applied: true`). The full `trace` is shown here; later responses abbreviate it.

### 3.2 Newsletter, archive proposed

Request body:

```json
{
  "id": "e2",
  "from": "newsletter@news.com",
  "to": [
    "you@company.com"
  ],
  "subject": "Weekly product insights",
  "body": "This week's top product growth strategies...",
  "date": "2025-11-11T08:00:00Z",
  "attachments": []
}
```

Response `201`:

```json
{
  "id": "4823594c10074da3803f5b8041fbc784",
  "email_id": "e2",
  "status": "pending_approval",
  "proposal": {
    "email_id": "e2",
    "summary": "Weekly product insights — from newsletter@news.com. This week's top product growth strategies...",
    "classification": "informational",
    "confidence": 0.85,
    "proposed_action": {
      "type": "archive"
    },
    "reasoning": "Keyword match suggests informational. | Drafting: Informational only.",
    "research_invoked": false,
    "override_applied": false,
    "needs_human_review": false,
    "trace": []
  },
  "decision": null,
  "reviewer": null,
  "comment": null,
  "error": null,
  "created_at": "2026-12-03T21:22:22+00:00",
  "updated_at": "2026-12-03T21:22:22+00:00"
}
```

No tool was called (`research_invoked: false`), so the `trace` is empty.

### 3.3 Interview invitation, delegate proposed

Request body:

```json
{
  "id": "e3",
  "from": "recruiter@companyx.com",
  "to": [
    "you@company.com"
  ],
  "subject": "Interview invitation",
  "body": "We'd love to invite you to interview for role X. Are you available next week?",
  "date": "2025-11-10T09:00:00Z",
  "attachments": []
}
```

Response `201`:

```json
{
  "id": "2d554a0359594cbf81da400bf8def1e0",
  "email_id": "e3",
  "status": "pending_approval",
  "proposal": {
    "email_id": "e3",
    "summary": "Interview invitation — from recruiter@companyx.com. We'd love to invite you to interview for role X. Are you available next week?",
    "classification": "delegate",
    "confidence": 0.8,
    "proposed_action": {
      "type": "delegate",
      "assignee": "recruiting@company.com",
      "note": "Please triage this request"
    },
    "reasoning": "Keyword match suggests delegate. | Drafting: Belongs with another team.",
    "research_invoked": true,
    "override_applied": false,
    "needs_human_review": false,
    "trace": "[1 steps, see section 3.1]"
  },
  "decision": null,
  "reviewer": null,
  "comment": null,
  "error": null,
  "created_at": "2026-12-03T21:22:22+00:00",
  "updated_at": "2026-12-03T21:22:22+00:00"
}
```

The triage agent looked up the sender's thread history before the drafting agent proposed a delegation.

### 3.4 Meeting request, schedule proposed

Request body:

```json
{
  "id": "e4",
  "from": "pm@company.com",
  "to": [
    "you@company.com"
  ],
  "subject": "Design review",
  "body": "Can we schedule 30 minutes for the design review before the release?",
  "date": "2025-11-12T15:30:00Z",
  "attachments": []
}
```

Response `201`:

```json
{
  "id": "a788924420ba4db8aefc25bfa3a0f37f",
  "email_id": "e4",
  "status": "pending_approval",
  "proposal": {
    "email_id": "e4",
    "summary": "Design review — from pm@company.com. Can we schedule 30 minutes for the design review before the release?",
    "classification": "schedule",
    "confidence": 0.88,
    "proposed_action": {
      "type": "schedule",
      "time_suggestion": "2025-11-13 10:00-10:30"
    },
    "reasoning": "Keyword match suggests schedule. | Drafting: First free slot from calendar.",
    "research_invoked": true,
    "override_applied": false,
    "needs_human_review": false,
    "trace": "[2 steps, see section 3.1]"
  },
  "decision": null,
  "reviewer": null,
  "comment": null,
  "error": null,
  "created_at": "2026-12-03T21:22:22+00:00",
  "updated_at": "2026-12-03T21:22:22+00:00"
}
```

The drafting agent called `check_calendar` to pick the first free slot.

Copy the `id` from each response; the next calls use it. Below, run ids are shortened.

## 4. Inspect a run (`GET /api/runs/{id}`)

`GET /api/runs/{id}` returns `200` with the same body as the submit response: `status` is still `pending_approval`, `decision` is `null`, and `proposal.trace` lists every tool call the agents made (`agent`, `step`, `tool`, `arguments`, `result`, `ok`).

## 5. Decide (`POST /api/runs/{id}/decision`)

The body has `decision` (`approve`, `edit` or `reject`), an optional `comment`, and, **only for `edit`**, an `action`. The reviewer is taken from your API key, so do not send one. In Swagger, delete the pre-filled `"action": {}` line for approve and reject.

### 5.1 Approve

`POST /api/runs/138c5fbd.../decision`

```json
{
  "decision": "approve",
  "comment": "looks good"
}
```

Response `200`, `status` is now `executed`:

```json
{
  "id": "138c5fbd90da4f50a535b10fecfd42ab",
  "email_id": "e1",
  "status": "executed",
  "proposal": {
    "email_id": "e1",
    "summary": "Quick sync about Q4 fundraising — from ceo@startup.com. Hi — can we have a 20-minute sync tomorrow to discuss the Q4 fundraising plan? Need to finalize the investor list and pi",
    "classification": "urgent",
    "confidence": 0.9,
    "proposed_action": {
      "type": "reply",
      "draft": "Thanks for flagging — I can discuss this today. When works for you? I also see this ties back to an open thread on our end — flagging that here too."
    },
    "reasoning": "Looked like schedule, but history shows an open escalation, so treating as urgent. | Drafting: Urgent, reply today.",
    "research_invoked": true,
    "override_applied": true,
    "needs_human_review": false,
    "trace": "[1 steps, see section 3.1]"
  },
  "decision": "approve",
  "reviewer": "kastureema",
  "comment": "looks good",
  "error": null,
  "created_at": "2026-12-03T21:22:21+00:00",
  "updated_at": "2026-12-03T21:22:29+00:00"
}
```

### 5.2 Reject

`POST /api/runs/4823594c.../decision`

```json
{
  "decision": "reject",
  "comment": "newsletter, nothing to do"
}
```

Response `200`, `status` is `rejected`. Nothing is written to the outbox.

```json
{
  "id": "4823594c10074da3803f5b8041fbc784",
  "email_id": "e2",
  "status": "rejected",
  "proposal": {
    "email_id": "e2",
    "summary": "Weekly product insights — from newsletter@news.com. This week's top product growth strategies...",
    "classification": "informational",
    "confidence": 0.85,
    "proposed_action": {
      "type": "archive"
    },
    "reasoning": "Keyword match suggests informational. | Drafting: Informational only.",
    "research_invoked": false,
    "override_applied": false,
    "needs_human_review": false,
    "trace": []
  },
  "decision": "reject",
  "reviewer": "kastureema",
  "comment": "newsletter, nothing to do",
  "error": null,
  "created_at": "2026-12-03T21:22:22+00:00",
  "updated_at": "2026-12-03T21:22:29+00:00"
}
```

### 5.3 Edit and approve

Send a corrected action. It needs a `type`; the other fields depend on it (`reply`: `draft`; `schedule`: `time_suggestion`; `delegate`: `assignee` and `note`; `archive` and `ignore`: nothing else). The edit is validated first, then the corrected action is what gets executed.

`POST /api/runs/2d554a03.../decision`

```json
{
  "decision": "edit",
  "comment": "send to the recruiting lead",
  "action": {
    "type": "delegate",
    "assignee": "recruiting-lead@company.com",
    "note": "Please reply to this interview invite."
  }
}
```

Response `200`, `status` is `executed` and the outbox row holds the **edited** action, not the original proposal:

```json
{
  "id": "2d554a0359594cbf81da400bf8def1e0",
  "email_id": "e3",
  "status": "executed",
  "proposal": {
    "email_id": "e3",
    "summary": "Interview invitation — from recruiter@companyx.com. We'd love to invite you to interview for role X. Are you available next week?",
    "classification": "delegate",
    "confidence": 0.8,
    "proposed_action": {
      "type": "delegate",
      "assignee": "recruiting@company.com",
      "note": "Please triage this request"
    },
    "reasoning": "Keyword match suggests delegate. | Drafting: Belongs with another team.",
    "research_invoked": true,
    "override_applied": false,
    "needs_human_review": false,
    "trace": "[1 steps, see section 3.1]"
  },
  "decision": "edit",
  "reviewer": "kastureema",
  "comment": "send to the recruiting lead",
  "error": null,
  "created_at": "2026-12-03T21:22:22+00:00",
  "updated_at": "2026-12-03T21:22:29+00:00"
}
```

### 5.4 Approve a scheduled meeting

`POST /api/runs/a7889244.../decision`

```json
{
  "decision": "approve"
}
```

Response `200`, `status` is `executed`.

## 6. Error cases

### 6.1 A second decision on the same run

`POST /api/runs/138c5fbd.../decision` with the same body again returns `409`:

```json
{
  "detail": "run 138c5fbd90da4f50a535b10fecfd42ab is not awaiting approval"
}
```

One decision per run is enforced by an atomic database update, so two clicks or two reviewers cannot both act.

### 6.2 An edit that is missing a field

```json
{
  "decision": "edit",
  "action": {
    "type": "reply"
  }
}
```

Returns `422`; nothing is changed and the run stays `pending_approval`:

```json
{
  "detail": [
    {
      "type": "missing",
      "loc": [
        "body",
        "action",
        "reply",
        "draft"
      ],
      "msg": "Field required",
      "input": {
        "type": "reply"
      }
    }
  ]
}
```

### 6.3 The Swagger default `"action": {}`

Leaving the pre-filled empty `action` in a body returns `422`:

```json
{
  "detail": [
    {
      "type": "union_tag_not_found",
      "loc": [
        "body",
        "action"
      ],
      "msg": "Unable to extract tag using discriminator 'type'",
      "input": {},
      "ctx": {
        "discriminator": "'type'"
      }
    }
  ]
}
```

Fix: delete the `action` line, or give it a `type`.

### 6.4 Unknown run id

`GET /api/runs/doesnotexist` returns `404`:

```json
{
  "detail": "run not found"
}
```

### 6.5 A missing or wrong API key

Any protected endpoint without a valid `X-API-Key` returns `401`, and nothing changes:

```json
{
  "detail": "Missing or invalid API key"
}
```

If `REVIEWER_KEYS` is not set at all, protected endpoints return `503` instead, so an unconfigured server stays locked:

```json
{
  "detail": "Authentication is not configured: set REVIEWER_KEYS in .env and restart"
}
```

### 6.6 A reviewer name in the body

The reviewer is never taken from the request. Sending one returns `422` and the run stays `pending_approval`:

```json
{
  "detail": [
    {
      "type": "extra_forbidden",
      "loc": [
        "body",
        "reviewer"
      ],
      "msg": "Extra inputs are not permitted",
      "input": "someone-else"
    }
  ]
}
```

## 7. List runs and the outbox

`GET /api/runs` lists every run; add `?status=pending_approval` to filter. `GET /api/outbox` shows what "would have been sent": one row per approved or edited run, none for the rejected one. Response `200`:

```json
[
  {
    "run_id": "a788924420ba4db8aefc25bfa3a0f37f",
    "email_id": "e4",
    "action_json": "{\"type\": \"schedule\", \"time_suggestion\": \"2025-11-13 10:00-10:30\"}",
    "approved_by": "kastureema",
    "executed_at": "2026-12-03T21:22:29+00:00"
  },
  {
    "run_id": "2d554a0359594cbf81da400bf8def1e0",
    "email_id": "e3",
    "action_json": "{\"type\": \"delegate\", \"assignee\": \"recruiting-lead@company.com\", \"note\": \"Please reply to this interview invite.\"}",
    "approved_by": "kastureema",
    "executed_at": "2026-12-03T21:22:29+00:00"
  },
  {
    "run_id": "138c5fbd90da4f50a535b10fecfd42ab",
    "email_id": "e1",
    "action_json": "{\"type\": \"reply\", \"draft\": \"Thanks for flagging \\u2014 I can discuss this today. When works for you? I also see this ties back to an open thread on our end \\u2014 flagging that here too.\"}",
    "approved_by": "kastureema",
    "executed_at": "2026-12-03T21:22:29+00:00"
  }
]
```

## 8. Restart safety

State is saved to SQLite when the run pauses. To see it: submit an email, stop the server (Ctrl+C), start it again, then `GET /api/runs/{id}` and decide as normal. The run is still `pending_approval`.

## 9. Not shown here

The policy gate routes an urgent or delegate email with confidence below 0.75 straight to a human without calling the drafting model. The scripted mock never returns a confidence that low, so you cannot trigger it in Swagger with the mock. It is covered by the gate tests and will appear with a real model on ambiguous emails (`needs_human_review: true` in the proposal).

## 10. Authentication checks

Run against the mock model with `REVIEWER_KEYS=kastureema:<key>` in `.env`. Start the server in one terminal:

```bash
LLM_PROVIDER=mock python3 -m uvicorn app.main:app
```

In a second terminal, load the key from `.env` and fetch a sample email:

```bash
KEY=$(grep '^REVIEWER_KEYS=' .env | cut -d: -f2)
E=$(curl -s localhost:8000/api/emails | python3 -c "import sys,json; print(json.dumps(json.load(sys.stdin)[0]))")
```

**1. No key.** Result: `401`.

```bash
curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/api/runs
```

**2. Wrong key.** Result: `401`.

```bash
curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/api/runs -H "X-API-Key: wrong"
```

**3. Open endpoints, no key.** Result: `200` and `200`.

```bash
curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/health
curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/api/emails
```

**4. Create a run with the key.** Result: `201`, status `pending_approval`. Copy the `id`.

```bash
curl -s -XPOST localhost:8000/api/runs -H "X-API-Key: $KEY" -H 'content-type: application/json' -d "$E"
```

**5. Try to name a reviewer in the body.** Result: `422`, `extra_forbidden`. The run stays pending.

```bash
curl -s -XPOST localhost:8000/api/runs/<id>/decision -H "X-API-Key: $KEY" -H 'content-type: application/json' -d '{"decision":"approve","reviewer":"someone-else"}'
```

**6. Approve with the key only.** Result: `200`, status `executed`.

```bash
curl -s -XPOST localhost:8000/api/runs/<id>/decision -H "X-API-Key: $KEY" -H 'content-type: application/json' -d '{"decision":"approve"}'
```

**7. Read the outbox.** Result: `200`, and the newest row has `approved_by` set to `kastureema`, the identity tied to the key.

```bash
curl -s localhost:8000/api/outbox -H "X-API-Key: $KEY"
```

The approver is taken from the key, never from the request. With no keys configured, protected endpoints return `503`. An automated test covers that case.

![Server log for the checks](images/auth-checks.png)
