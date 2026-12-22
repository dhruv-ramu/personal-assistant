# Prompt 2 (Gate B1) plan — real AI chat, streaming, media

Branch `gate-b1-chat-media`, stacked on `gate-a-foundation`. Updated as work proceeds.

## Baseline (verified 2026-12-21, before editing)
Gate A: 70 backend tests, 19 Swift tests, simulator UI test, `make demo`, `make backup-test` all passing
(docs/build_report.md). Xcode 27.3 selected; iPhone 13 signed install works (Personal Team).

## Naming
Prompt 2 says `JARVIS_*`; this repo already uses Della everywhere (package `della`, env `DELLA_*`).
Mapping: `JARVIS_<X>` → `DELLA_<X>`. Provider keys keep their vendor names (`ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`). No rename ADR needed.

## Owner constraint for this session
No API keys exist yet. Every live-provider path is implemented and contract-tested against recorded
provider stream fixtures, but **live calls are NOT VERIFIED**. See "Deferred until keys" below.

## Design (details in ADR-0002 and docs/chat_stream_protocol.md)
- `conversations` table; existing `messages` gain `conversation_id`, `status`, `run_id`; Gate A
  history is backfilled into one conversation per (owner, domain).
- `POST /v1/chat/turns` (idempotent) commits user message + pending assistant message + `ai_runs`
  row + budget reservation + `ai.generate` job in one transaction.
- A dedicated **ai-worker** process consumes `ai.*` / `artifact.*` / `transcription.*` jobs so slow
  model calls never delay reminder jobs on the main worker.
- Provider stream → normalized events → batched `ai_run_events` rows (monotonic `seq`) →
  SSE `GET /v1/chat/runs/{id}/events` (DB polling; no Redis). Incremental `text_delta` spans.
- Unknown-outcome generations are never retried automatically: a reclaimed job finds the run
  `running` and marks it `interrupted`.
- Budget: per-owner row lock, conservative upper-bound reservation in `ai_usage_ledger`
  (NUMERIC), reconciled with provider-reported usage.
- Artifacts: raw-body streaming upload, size caps, magic-byte sniffing, Pillow/pypdf/mutagen
  validation, private blob dir (0600 files, generated keys), authenticated download only.
- PDF text extraction per page (pypdf), `requires_ocr` when no text layer.
- Transcription adapter (OpenAI over HTTPS, feature-flagged) + deterministic mock; jobs deduped.

## Ordered tasks and status
| # | Task | Acceptance IDs | Status |
|---|---|---|---|
| A1 | Settings, model registry, pricing, provider protocol, mock + Anthropic adapters | B1-17,18,20,21,34 | done |
| A2 | Migration 0003: conversations, runs, events, ledger, attachments, segments, transcription jobs | B1-15 | done |
| A3 | Turn submission, budget reservation, generation handler, event persistence, cancel | B1-08,09,10,12,13,14,16,19 | done |
| A4 | SSE endpoint, run status, conversations API, usage/status API | B1-01,11 | done |
| A5 | iOS: conversation list, streaming client with replay/dedupe, stop/retry | B1-30,31 | done |
| B1 | Blob storage + upload/download/delete with validation | B1-02,04,05,07,23 | done |
| B2 | Image context + capability checks | B1-24 | done |
| B3 | PDF extraction + grounded context with page refs | B1-25,26,06 | done |
| B4 | iOS PhotosPicker / fileImporter / attachment tray | B1-32 | done |
| C1 | Transcription jobs + adapters | B1-28,29 | done |
| C2 | iOS recorder/playback/transcribe | B1-27 | done (device test pending) |
| D | Docs, test report, UI test, commit | B1-33 | done |

## Deferred until keys exist (owner action, then one capped smoke test each)
- Live Anthropic chat (text, vision, tool proposal) — needs `ANTHROPIC_API_KEY` + lane model IDs.
- Live OpenAI transcription — needs `OPENAI_API_KEY`, model ID and a configured per-minute price.
- Provider-side spending caps (console settings) — owner only.

## Outcome
All tasks implemented and tested (see PROMPT_2_TEST_REPORT.md). Found and fixed during the work:
deadlock between concurrent budget reservations and FK share locks; text accepted after Stop; mock
model reading the wall clock; idempotency-safe reconnect semantics. Docker image rebuild blocked by
Docker Desktop networking (verified with `uv`-run processes instead).
