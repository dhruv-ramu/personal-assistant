# Chat stream protocol (Gate B1)

## Submitting a turn
`POST /v1/chat/turns` with `Idempotency-Key` (the app uses `turn:<client_event_id>`):
```json
{"conversation_id": null, "client_event_id": "<uuid>", "text": "…",
 "attachment_ids": ["<uuid>"], "requested_model_lane": "balanced", "security_domain": "personal"}
```
→ `202 {"data": {"conversation_id","user_message_id","assistant_message_id","run_id","run_state":"queued","stream_path"}}`

Before anything is saved the server checks: provider/model configured (`503 provider_not_configured`),
attachments owned + same domain + ready (`404` / `422 attachment_processing`), model capability
(`422 model_capability_unsupported`), rate limit (`429`), one active run (`429 too_many_active_runs`)
and budget (`402 budget_exhausted`). Then one transaction stores the user message, a `pending`
assistant message, the run, a budget reservation and the `ai.generate` job.

Idempotency: same key + same body → same receipt; same key + different body → `409`; a different
key with the same `client_event_id` → the existing receipt (offline-outbox retries). A retry can never
start a second generation.

## Events
`GET /v1/chat/runs/{run_id}/events?after=<seq>` (or `Last-Event-ID`), bearer header only.
```
id: 7
event: text_delta
data: {"text":"incremental span","seq":7}
```
| event | data | terminal |
|---|---|---|
| `run_queued` | `run_id, model, is_mock` | |
| `run_started` | `model, context_limited, sources[]` | |
| `text_delta` | `text` — **incremental span**, never cumulative | |
| `cancel_requested` | — | |
| `proposal_rejected` | `reason` (model suggestion was invalid/ambiguous; nothing created) | |
| `usage_update` | `input_tokens, output_tokens, estimated_usd, usage_source` | |
| `run_completed` | `assistant_message_id, final_text, proposal, stop_reason` | ✔ |
| `run_failed` | `code, retryable, message, partial_text` | ✔ |
| `run_cancelled` | `partial_text` | ✔ |

`seq` is monotonic per run and starts at 1. Delivery is **at-least-once**: clients apply an event only
if `seq > last_applied` (see `RunTranscript.apply` in DellaCore). Comments (`: heartbeat`) arrive
every 15 s. The server closes the stream after a terminal event, after 10 minutes
(`stream_timeout` with `resume_after`), or when the session stops being valid (re-checked every 30 s).

Text deltas are flushed in batches (≥400 chars or 250 ms) in the same transaction that appends to the
assistant message, so `GET /v1/chat/runs/{id}` always equals the concatenated deltas.

## Terminal semantics
- `completed`: the provider stream ended normally and the final text committed. Only this state shows
  as a normal answer.
- `failed`: no text was produced. `interrupted`: partial text kept, marked as such.
- `cancelled`: the owner pressed Stop. Text arriving after the stop request is discarded.
- A worker crash mid-generation leaves the run `running`; when the job is reclaimed the handler marks it
  `interrupted` (`worker_restarted`) and **does not call the provider again**. Retry is a new turn the
  owner chooses.

## Reconnect (client)
`RunFollower` streams from `after=lastSeq`; on network loss it backs off (0.5–8 s, 4 attempts) and
resumes; afterwards, or on relaunch, it reads `GET /v1/chat/runs/{id}` (authoritative text, state,
`last_event_seq`). Assistant messages with status `pending`/`processing` are resumed on screen load.

## Cancellation
`POST /v1/chat/runs/{id}/cancel` is idempotent. Queued → `cancelled` immediately (budget released).
Running → `cancel_requested`; the worker stops at its next flush and closes the provider stream.
Completed/failed runs are returned unchanged — a finished answer is never relabelled.

## Retention
Events are kept with the run; message text is canonical. Pruning old events is safe because clients
fall back to run status (pruning job: Gate F).
