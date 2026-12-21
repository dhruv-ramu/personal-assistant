# ADR-0002: Chat streaming, runs and media for a single-owner system

Status: accepted (2026-12-21, Gate B1).

## Decisions
| Topic | Choice | Why | Alternatives rejected |
|---|---|---|---|
| Transport | SSE over HTTPS (`text/event-stream`), bearer header | Simple, proxy-friendly, resumable with `Last-Event-ID`; URLSession streams bytes natively | WebSockets (bidirectional not needed), long-poll only (laggy) |
| Event source | `ai_run_events` rows polled every 300 ms by the SSE handler | One owner ⇒ negligible load; durable, replayable, survives API restarts; no new infra | Redis pub/sub (new service), LISTEN/NOTIFY (optional later acceleration) |
| Delta format | Incremental spans, batched (400 chars / 250 ms) | Bounded write amplification; exact canonical text in `messages.body` | Cumulative text per event (O(n²) bytes) |
| Generation worker | Separate `ai-worker` process (`della worker --queue ai`) | A slow paid call never delays reminders | Same worker (head-of-line blocking) |
| Duplicate billing | Provider called at most once per run; reclaimed `running` runs become `interrupted` | Unknown-outcome calls may already be billed | Automatic regeneration |
| Budget | Per-owner `FOR NO KEY UPDATE` lock, conservative reservation, settle with provider usage | Atomic under concurrency without deadlocking FK inserts | Advisory counts without locking (races) |
| Provider SDK | Official `anthropic` Python SDK (2.x), streaming helper, `max_retries=1` | Correct event parsing; SDK only retries unbilled pre-stream failures | Raw HTTP |
| Model choice | Lanes configured by env; no defaults; registry with versioned prices | Never guess a model ID or silently upgrade cost | Hard-coded "best" model |
| Proposals | `propose_task` tool (strict schema, `tool_choice: auto`), validated server-side, owner confirms | Model never writes; ambiguous times dropped | Free-text parsing; auto-create |
| Media storage | Local private volume behind `BlobStore` | Cheap, private, swappable for S3-compatible storage | Public static files; DB blobs |
| PDF | Server-side text extraction per page; page markers in context | Real page references, provider-agnostic, cheaper than sending whole PDFs | Native PDF document blocks (later option) |
| Transcription | Separate adapter + feature flag + owner-configured price | Chat key ≠ speech-to-text; explicit cost | On-device Speech framework (later option) |
| Local cache | Still the JSON-file outbox (now with conversation + attachment ids) | Gate C ADR decides GRDB vs SwiftData | — |

## Consequences
- Two extra processes in production (ai-worker). `/health/worker` monitors it.
- Events table grows with usage; pruning finished runs is safe (clients fall back to run status).
- Prices in the registry will drift; owners must reconcile with provider invoices.
