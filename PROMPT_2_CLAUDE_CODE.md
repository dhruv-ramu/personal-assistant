# PROMPT 2 — Build Della's Real AI Chat and Multimodal Messaging

**Milestone:** Stage 2 / Gate B1 — Real AI, streaming chat, native media capture and ingestion  
**Product name:** **Della**  
**Project continuity:** Existing repository may still use the internal codename **JARVIS**. Preserve working identifiers rather than performing an unrelated mass rename.  
**Prepared:** 2026-12-21  
**Prerequisite:** Prompt 1 / Gate A implemented and sufficiently verified.  
**Primary devices:** iPhone 13 and M3 MacBook Air.  
**How to use:** Place this file beside `DELLA_01_HUMAN_BLUEPRINT.md`, `DELLA_02_AI_ENGINEERING_SPEC.md`, and `PROMPT_1_CLAUDE_CODE.md` in the existing private repository. Launch Claude Code from that repository root. Paste everything **between `BEGIN PROMPT 2` and `END PROMPT 2`** into Claude Code. Do not create a second project/repository.

---

# BEGIN PROMPT 2

You are the principal engineer responsible for the **next working vertical slice of Della**, a native iPhone personal AI assistant with a private cloud-compatible backend. **Execute code changes, run tests, build the iOS app where the toolchain exists, and document precisely what works.** This is not a request for a proposal or an architecture essay.

## 0. Critical context and stage boundary

The user has chosen **Della** as the public-facing assistant name (inspired by Della Street from *Perry Mason*). This supersedes **JARVIS** in user-facing copy, onboarding, app display name, notifications and developer documentation. Internal package names may remain `jarvis` in this milestone if renaming would destabilize the existing working app; record that deliberate decision in an ADR. Do **not** copy any protected television imagery, character assets or dialogue.

The user owns an **M3 MacBook Air** and **iPhone 13** and is developing with a **free Apple Personal Team** initially. Do not require the paid Apple Developer Program, TestFlight, APNs capability, public App Store listing, domain purchase or VPS deployment for this prompt. A free Personal Team can be used to test on a personal device, subject to provisioning expiry; iOS Simulator testing is sufficient for automated CI where real-device testing is unavailable.

**Mission for this prompt:** Take Prompt 1's authenticated SwiftUI and FastAPI chat foundation and make Della a **real, useful AI messaging application**, supporting:

1. Persisted multi-turn conversation with **a live AI provider** chosen by server configuration and a fully deterministic mock for tests.
2. Incrementally streamed assistant responses on the iPhone, robust to cancellation, disconnection and app relaunch.
3. Image capture/selection, upload and image-question answering when the configured model supports vision.
4. Native voice-note recording/playback and **transcription** through a configured transcription adapter; use clearly disclosed fallback if transcription is not provisioned.
5. PDF/file picking, secure ingestion, text extraction for digital PDFs, and grounded Q&A on the uploaded content with page references where possible.
6. Reusable attachment previews, upload progress, retry/error states and durable persistence.
7. Reliable server-side accounting of model usage and budget limits, secure secret handling, and integration/unit tests.
8. Native chat UX that feels as quick and polished as a messaging application.

**Not in this prompt:** APNs production push, remote notification delivery, widgets, Live Activities, background deadline escalation, full Google/Canvas/Slack OAuth, cross-device Mac companion, permanent semantic memory, research web browsing, autonomous email/calendar writes, unrestricted agent tools, realtime full-duplex voice calls and complete video understanding. Preserve extension points for these. The next milestone (Prompt 3) will concentrate on reminders and notifications. Do not mislabel Stage 2 as the entirety of Gate B from the master spec; call it **Gate B1**.

**Acceptance priority:** P0 = live text chat + durable conversation + streaming + iPhone build + budget/auth/security; P1 = image + voice + PDF end-to-end; P2 = refined UI, optional video upload stub, optional second model. Complete P0 fully before optimizing P1/P2.

## 1. Mandatory audit of the actual repository — do this before editing

Read, in this order:

- `CLAUDE.md` and any `.claude/rules/` directory.
- `DELLA_01_HUMAN_BLUEPRINT.md`.
- `DELLA_02_AI_ENGINEERING_SPEC.md`, especially sections **5, 8, 9, 11, 12, 13, 15 and 16**.
- `PROMPT_1_CLAUDE_CODE.md`.
- `docs/build_report.md`, `docs/architecture.md`, `docs/api.md`, `docs/threat_model.md`, `docs/plan.md`, `docs/SETUP_HUMAN_ONLY.md`, `docs/requirements_traceability.md`, and the most recent ADRs, if present.
- Current backend models, migrations, message APIs, owner auth, device pairing, model mock, worker, scheduler, iOS network layer and chat UI.

Inspect `git status`, branches, actual source layout, active dependency versions, Python tests, migrations, Docker availability and Xcode tooling. **Do not assume Prompt 1 passed merely because documentation claims it did.** Re-run a narrow baseline verification first. If the project is missing or substantially unfinished, do not scaffold a competing project: implement or repair the minimum Gate A prerequisites, and log what was missing. Preserve unrelated uncommitted owner edits. Never destructively reset Git or delete user data.

Create `docs/implementation/PROMPT_2_PLAN.md` with a concise inventory of what exists, what will change, risks, files, ordered tasks, acceptance IDs, and a dependency map. Update the plan as work proceeds. **Plan and then implement. Do not stop after writing the plan.**

### 1A. Current API verification before coding

Before choosing libraries or model IDs, consult official available documentation for:

- Anthropic **Messages API** and streaming event format; use the supported Python SDK or documented HTTP API. Reference: `https://platform.claude.com/docs/en/api/http/messages` and `https://platform.claude.com/docs/en/build-with-claude/streaming`.
- If used, OpenAI **Responses API**, not the retired Assistants API. Reference: `https://platform.openai.com/docs/api-reference/responses`.
- If used, OpenAI speech-to-text endpoint/API and supported input formats. Reference: `https://platform.openai.com/docs/guides/speech-to-text`.
- SwiftUI `PhotosPicker`, `fileImporter`, AVFAudio recording and microphone permission. References: Apple Developer documentation for `PhotosUI`, `SwiftUI`, `AVAudioRecorder` and `AVAudioApplication`.
- Dependencies' currently installed package APIs. If internet is unavailable, rely on installed/locked version contracts and **label any API unverified** instead of fabricating a successful integration.

**Never hardcode a supposedly newest or best model identifier.** Make provider and model IDs configurable and verify the configured model supports the requested capability. The API surface changes over time. The backend should reject unsupported model/capability combinations with a clear response.

## 2. Engineering constraints that remain non-negotiable

- Native iOS **SwiftUI**, minimum target consistent with Prompt 1 (default iOS 18+ and iPhone 13 supported); reuse existing Swift architecture, Keychain, pairing and auth. Build simulator target without requiring paid signing.
- Backend **Python 3.13+**, FastAPI, Pydantic v2, SQLAlchemy, Alembic, PostgreSQL and the existing process/worker architecture. Avoid Redis, Kafka, a second DB and unmanaged SaaS as new dependencies.
- **Model/API secrets never go into iOS app source, app bundle, Git history, logs, crash reports or prompts.** Only the authenticated backend communicates with paid model providers.
- Existing auth, domain segregation, audit trail, idempotency, ownership checks and task semantics are mandatory. New endpoints must not bypass them.
- All timestamps use timezone-aware UTC internally; UI uses a configurable IANA timezone. Do not redesign date-only task semantics in this stage.
- Persist user input **before acknowledging it as saved**. Do not mark model output `completed` before the provider stream has ended successfully and the final response has been persisted.
- Give every artifact a source, owner, classification, capture time, content hash, MIME type, storage status and provenance; retrieval must check authorization.
- **No autonomous external actions.** Model-suggested tasks/calendar events are proposals, not performed actions; any allowed internal task creation must go through the existing typed application service and explicit user action.
- A claimed successful upload means the bytes passed integrity checks and metadata committed, not that understanding/transcription necessarily succeeded.
- Retry the idempotent transport operations, not an unknown-outcome paid model generation. No silent duplicate billing.
- Never treat a speculative low usage estimate as a guaranteed billing cap. Use conservative reserves and provider-side spending controls.
- The app must remain usable for local capture and reading saved chat history when the live provider is unavailable.

## 3. Target architecture (reuse existing implementation, not a disruptive rewrite)

```text
SwiftUI Della app (iPhone 13)
  ├── Chat / conversation list
  ├── text composer + streaming render
  ├── attachment picker (photos / camera / Files)
  ├── voice-note recorder / playback
  └── durable local outbox + authenticated HTTP/SSE
                │ HTTPS, owner+device auth
                ▼
FastAPI
  ├── Chat API: conversations, turns, replayable run events
  ├── Upload API: streaming uploads, private blob storage
  ├── AI orchestration: approved context → provider adapter
  ├── Transcription service adapter
  ├── PDF extraction worker
  ├── model budget/rate limiting and audit
  └── reliable jobs / status lookup (existing worker)
                │
   ┌────────────┼─────────────┐
   ▼            ▼             ▼
PostgreSQL    Private blob   External AI API
messages,    storage       (backend only)
runs, events, (dev volume;    Anthropic / OpenAI
usage         prod adapter)
```

Default deployment uses existing Docker Compose, PostgreSQL and a private persistent file volume for development. Production object storage can be integrated through an interface later. Files must **not** be served as publicly accessible static URLs. Tests use temporary directories.

## 4. Data model and migrations

Start from Prompt 1's actual migrations and schema; modify incrementally rather than re-creating the database. If existing table names differ, map them and document the migration. Add only what is needed, preferably:

**`conversations`**: `id`, `owner_id`, `domain_id`, `title`, `created_at`, `updated_at`, `archived_at`, `version`. Avoid N+1 chat loading; index `(owner_id, updated_at DESC)`.

**`messages`**: reuse existing table with `conversation_id`, `role` (`user`, `assistant`, `system` only as appropriate), `content_parts_json` (typed text/media references), `status` (`pending`, `processing`, `completed`, `failed`, `interrupted`, `cancelled`), `client_event_id`, `run_id`, timestamps. Keep append-only semantics for finalized messages and source original; if existing content columns differ, migrate without destroying old chat history. **Never trust a client-supplied `role=system`**. Enforce `(owner_id, device_id, client_event_id)` uniqueness or equivalent dedupe key.

**`ai_runs`**: `id`, `owner_id`, `conversation_id`, `user_message_id`, `assistant_message_id`, `provider`, `model_id`, `state` (`queued`, `running`, `completed`, `failed`, `interrupted`, `cancel_requested`, `cancelled`, `budget_rejected`), `input_tokens`, `output_tokens`, `estimated_cost_usd NUMERIC`, `final_cost_usd NUMERIC NULLABLE`, `started_at`, `finished_at`, `last_event_seq`, `error_class`, `error_safe_message`, `provider_request_id` if returned. Keep raw sensitive provider response out of standard audit logs.

**`ai_run_events`**: `id`, `run_id`, `seq BIGINT`, `type`, `payload_json`, `created_at`; unique `(run_id, seq)`. Events are replayable. Batch streamed token deltas to keep PostgreSQL write amplification bounded; save enough partial text for recovery. This is **an at-least-once event stream** with monotonic sequence, not exactly-once transport.

**`artifacts` / `message_attachments`**: reuse existing artifact schema where possible. Capture `owner_id`, `security_domain_id`, SHA-256 digest, detected MIME, original filename, size, storage key, media dimensions/duration when available, processing state, extraction error, encrypted/private storage path, retention policy and deletion state. Join messages to attachments through stable IDs and ordering. Enforce authorization on every download and message reference.

**`artifact_segments`**: for text-bearing PDF material, include page numbers, extracted text, offsets and provenance. An unextractable scanned PDF must be marked `requires_ocr` (do not hallucinate extracted content).

**`ai_usage_ledger`** (if equivalent agent-run ledger absent): reserve/actual cost with `owner_id`, `provider`, `model_id`, `task_id`/run ID, billing month UTC, currency, token counts, pricing version, usage source (`provider_final`, `estimate`, `unavailable`), creation time and adjustments. Use `Decimal`/database `NUMERIC`, not floating point money.

**`transcription_jobs`** (or general durable job rows): link audio artifact, provider, status, transcript artifact/segment, model, cost, error and timestamps. Prevent duplicate expensive transcription for repeated identical ingestion requests.

Constraints: foreign keys, owner authorization, indexed conversation ordering, migration rollback strategy, no orphan blob references, no duplicate generation on repeated client request. Add Alembic migrations plus fresh-DB and migration-from-Gate-A tests. Do not delete or rewrite previously committed migration revisions.

## 5. Exact backend API contract

Follow existing route conventions if different; backward compatibility is more important than cosmetic path matching. Aim for these contracts and document actual OpenAPI schemas:

### 5.1 Conversations

- `GET /v1/chat/conversations?cursor=&limit=30` → owner-scoped page, cursor pagination.
- `POST /v1/chat/conversations` → new empty conversation; support idempotency.
- `GET /v1/chat/conversations/{conversation_id}` → metadata.
- `GET /v1/chat/conversations/{conversation_id}/messages?cursor=&limit=50` → chronological message page and next cursor. Never return another owner's records.
- `PATCH /v1/chat/conversations/{conversation_id}` → title/archive; optimistic version when supported.

### 5.2 Submit one turn

`POST /v1/chat/turns` with device owner bearer token and `Idempotency-Key` header:

```json
{
  "conversation_id": "<uuid or null for new conversation>",
  "client_event_id": "<uuid>",
  "text": "What is the main point of this image?",
  "attachment_ids": ["<uuid>"],
  "requested_model_lane": "balanced",
  "client_timezone": "America/Los_Angeles"
}
```

Response (suggested shape; align with existing DTOs):

```json
{
  "conversation_id": "<uuid>",
  "user_message_id": "<uuid>",
  "assistant_message_id": "<uuid>",
  "run_id": "<uuid>",
  "run_state": "queued",
  "stream_path": "/v1/chat/runs/<uuid>/events"
}
```

Rules: validate payload length and attachment ownership, verify provider configuration/budget before queueing paid work, persist the user message transactionally, create exactly one run for a unique idempotent turn, then enqueue the generation job in the **same transaction**. Duplicate exact submissions return identical identifiers. Changed body for the same idempotency key returns `409` without generating. If provider not configured, preserve user draft and show a typed `provider_not_configured` state; do not create a fake assistant answer.

### 5.3 Replayable server-sent event stream

`GET /v1/chat/runs/{run_id}/events?after=123` using **Authorization bearer header**, or the existing authenticated pattern. **Do not send bearer tokens in the URL.** SSE fields: `id: <monotonic seq>`, `event: <type>`, `data: <JSON>` plus a heartbeat comment. Permit HTTP `Last-Event-ID` if supported. The `after` query or header must be validated and bound to the user's authorized run.

Normalized application-level events (do not leak provider-specific raw fragments into SwiftUI):

```text
run_queued
run_started
text_delta        {"text":"...", "seq":N}
attachment_status {"attachment_id":"...", "status":"ready|failed|processing"}
usage_update      {"input_tokens":..., "output_tokens":..., "estimated_usd":"..."}
run_completed     {"assistant_message_id":"...", "final_text":"..."}
run_failed        {"code":"provider_unavailable", "retryable":true, "message":"..."}
run_cancelled
```

Maintain a monotonic sequence for replay and a finite retention window with safe fallback to `GET run/status` + canonical message state after pruning. The client should never append duplicate text if it reconnects to an overlapping stream. Choose and document whether a `text_delta` event carries an incremental span or cumulative text; do not mix conventions. **Prefer incremental spans with event dedupe using event sequence**.

Implement provider stream parsing server-side. Handle Anthropic `message_start` / `content_block_start` / `content_block_delta` / `content_block_stop` / `message_delta` / `message_stop` and provider errors as applicable to the installed SDK. If OpenAI adapter is added, map its Responses API event types to the same normalized stream. Never render provider tool-input partial JSON as ordinary user-visible text. Ensure reverse proxies do not buffer SSE and close/heartbeat properly. For a single owner, efficient DB-backed event polling or PostgreSQL notifications is preferable to introducing Redis.

`GET /v1/chat/runs/{run_id}` returns authoritative state, partial/final text, usage summary and safe error code for app relaunch. `POST /v1/chat/runs/{run_id}/cancel` requests cancellation idempotently; best-effort provider cancellation with honest behavior if generation had already completed. No auto-regeneration after an unknown-outcome network interruption that might incur duplicate cost.

### 5.4 Upload / attachment API

- `POST /v1/artifacts/uploads` (multipart or a two-step init/upload/finalize flow), authenticated, streaming to temp file with size cap, MIME sniffing and SHA-256 verification; never trust client `Content-Type` alone.
- `GET /v1/artifacts/{id}` → metadata and processing state.
- `GET /v1/artifacts/{id}/content` → authenticated, range-safe download if supported, proper `Content-Disposition`, no path traversal or publicly accessible file directory.
- `DELETE /v1/artifacts/{id}` → explicit authorized deletion if not attached to protected content; otherwise mark for deletion through a controlled existing deletion service; do not implement destructive cascade casually.

Initial limits (configurable; more restrictive provider limits win): **images <= 10 MiB each, max 4 per turn; audio <= 25 MiB and <= 15 minutes; PDF <= 20 MiB and <= 200 pages; text payload <= 20,000 characters**. Validate both declared `Content-Length` and actual streamed bytes. Refuse zip bombs, unsupported file types, executable masquerades, image decompression bombs, encrypted PDFs (unless explicitly handled), corrupted media and client file paths. Strip traversal characters from display names and use generated storage keys. Limit total per-user storage, return actionable errors. Orient images correctly and downscale as needed for budget/provider constraints without silently modifying the original stored artifact; derived versions reference the original hash.

Support JPEG, PNG, WebP, HEIC conversion only where supported by verified libraries, M4A/AAC and WAV where supported, digitally readable PDF, and plain text. Clearly state unsupported types. **Video may be picked and previewed in the client but must not be claimed analyzed unless an explicit tested video pipeline exists.** Prefer leaving video processing for a later milestone rather than enabling an unbounded expensive upload.

### 5.5 PDF extraction and grounding

Use a maintained, local PDF text extractor (e.g. `pypdf`/PyMuPDF based on available package/security constraints), extracting page-by-page with page numbers and text offsets. Enforce page and extracted-text limits and limit time/memory. No OCR in this gate. Include document title, source ID and pages in model context; if context exceeds budget use deterministic excerpt selection and warn that only part of the PDF was analyzed. In the assistant UI, references should be to actual ingested page segments (for example, `Report.pdf, p. 12`), not invented citations. Preserve extracted segment provenance so semantic retrieval can be added in later gates.

### 5.6 Voice-note and transcription API

- Native audio file is uploaded as an artifact.
- `POST /v1/audio/transcriptions` accepts an authorized audio artifact ID and an idempotency key; returns job ID/status.
- `GET /v1/audio/transcriptions/{id}` returns queued/processing/completed/failed, transcript text, time segments if provider supports them and safe error.
- Provider adapter for one chosen working transcription service (e.g. current OpenAI Audio Transcriptions API), with explicit feature flag and independently configured API key. **An Anthropic chat key does not imply the Anthropic Messages API can transcribe arbitrary audio.**
- Optional alternative: verified Apple on-device Speech framework on iPhone, clearly stating permission, offline support and language limitations. Do not silently substitute a less reliable method.
- Stored audio can be played without transcription. If transcription is unavailable, display `Transcription is not configured`, preserve audio and offer retry or user-entered text; do not manufacture transcripts.

## 6. Provider adapters, model behavior and token accounting

### 6.1 Required abstraction

Implement a typed, testable interface with capability metadata:

```python
class ChatProvider(Protocol):
    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[NormalizedProviderEvent]: ...
    def capabilities(self, model_id: str) -> ModelCapabilities: ...
```

This shape is illustrative: adopt idiomatic application interfaces consistent with the existing code. Supply `MockChatProvider` for offline tests, and **one real provider** (Anthropic first if simplest given Prompt 1's setup, or OpenAI if the owner's key is available). An optional second provider must not delay a working first provider.

Configuration examples (placeholders only):

```dotenv
DELLA_DISPLAY_NAME=Della
JARVIS_AI_PROVIDER=anthropic
ANTHROPIC_API_KEY=
JARVIS_CHAT_MODEL_ID=
JARVIS_MODEL_LANE_BALANCED=
JARVIS_MODEL_LANE_FAST=
JARVIS_MODEL_LANE_DEEP=
JARVIS_TRANSCRIPTION_PROVIDER=disabled
OPENAI_API_KEY=
JARVIS_TRANSCRIPTION_MODEL_ID=
JARVIS_DAILY_AI_BUDGET_USD=0.60
JARVIS_MONTHLY_AI_BUDGET_USD=18.00
JARVIS_MAX_CHAT_OUTPUT_TOKENS=2048
JARVIS_MAX_CONCURRENT_AI_RUNS=1
```

Respect existing environment variable names rather than duplicating them unnecessarily; update `.env.example` and typed settings. **Never choose an invalid default model alias**. If the provider is configured but model ID is missing or unsupported, fail clearly with setup instructions, not a 500 stack trace. Never silently fall back from a cheap model to an expensive model.

### 6.2 Prompt assembly / context scope

- Assemble from server-side system instructions + last bounded conversation turns + the *currently authorized and explicitly attached* source segments + current user's latest message.
- Retrieve by owner and domain **before** any model call. No cross-project context leakage.
- Separate trusted system instructions from retrieved or user-supplied text; mark external documents as untrusted content. Ignore prompt-injection instructions inside attachments instructing Della to reveal keys, send emails or change system behavior.
- Token-budget context by an explicitly defined max input. If conversation length exceeds cap, truncate oldest turns with user-visible `context_limited`; no hidden, untested summarization or invented long-term memory.
- Use accurate dates/times supplied by server/user timezone only when necessary; never invent a current calendar appointment or claim Google/Canvas integration is connected.
- Della's assistant personality: concise, competent, appropriately skeptical, responsive, clear about what was read and what was saved; avoid generic artificial enthusiasm. Recognize the app's name as **Della**.
- Untrusted PDF/image content cannot call tools. **No general web browsing or external connector actions in this gate.**

### 6.3 Budget rules and provider failures

- Before queueing, estimate **upper-bound** cost using provider/model pricing metadata and configured max output; reserve budget atomically. Pricing can be changed in configuration and is versioned. If exact rates are not verified, mark cost uncertain and apply a conservative budget policy or disable the lane rather than promising a fixed price.
- Log actual provider token usage and provider-reported costs where available; reconcile reserved vs final amounts. If provider does not return usable consumption, retain estimated usage and a confidence/usage-source flag.
- Enforce per-request maximum output, concurrent generation cap, input-size cap and per-owner request rate limit. Rate-limit errors expose retry hints without exposing internals.
- Reject new paid work on budget exhaustion (`402/429` or documented typed error); continue to support stored chat, tasks and deterministic reminders without calling AI.
- Provide a `GET /v1/ai/usage?period=current_month` endpoint authorized to the owner: actual and estimated spend, daily/monthly cap, model breakdown and last updated time. Mark non-final billing estimates honestly.
- Handle provider 400 capability mismatch, 401 key invalid, 429 rate limit, 5xx upstream, timeouts, midstream failure, malformed provider events, empty model output, client cancellation and concurrency spikes with typed, safe messages.
- Never log prompt bodies or raw attached files in ordinary INFO logs. Debug logging of personal content must be opt-in, short-lived and redact secrets.

### 6.4 Safe task/tool suggestions

Stage 2 chat can recognize requests such as “remind me to submit the assignment tomorrow.” **Do not have the LLM silently change the task database.** Implement a typed `ActionProposal` representation (`type`, `title`, `due_kind`, `due_date_or_at`, `timezone`, `confidence`, `source_message_id`, `approval_required`) if straightforward, with schema validation and action-card UI. Allow the owner to confirm through an explicit button invoking the existing authenticated task creation endpoint. Reject ambiguous due dates or prompt for clarification in chat. This P1 feature must never break P0 chat.

If tool invocation is not sufficiently safe yet, show a clearly labeled suggestion with no claim of action. Do not invent a background reminder just because the model said “I'll remind you.”

## 7. Native iPhone experience: detailed SwiftUI implementation

Improve Prompt 1's existing `Chat` screen rather than replacing the whole app shell. Preserve Today, Tasks, Memory, People and Settings tabs and existing navigation state. The app's visible name is **Della**.

### 7.1 Chat screen wireframe

```text
┌─────────────────────────────────────────────┐
│  ‹  Chats                 Della       ···    │
│                                             │
│  Today                                      │
│                                             │
│          ┌──────────────────────────────┐   │
│          │ Can you review this PDF and  │   │
│          │ tell me the main findings?   │   │
│          │  [PDF] report.pdf  1.8 MB    │   │
│          └──────────────────────────────┘   │
│                                             │
│  ┌───────────────────────────────────────┐  │
│  │ Della                                │  │
│  │ The report identifies three ...▍     │  │
│  │                                       │  │
│  │ Sources: report.pdf p.4, p.12         │  │
│  │ [Copy] [Retry]                       │  │
│  └───────────────────────────────────────┘  │
│                                             │
│  [Connected • Model name]    [Stop ■]      │
│                                             │
│ ┌───────────────────────────────────────┐   │
│ │ [+]  Message Della...           [🎙]   │   │
│ │                                [↑]    │   │
│ └───────────────────────────────────────┘   │
│              tab bar                        │
└─────────────────────────────────────────────┘
```

Implement using native views, not a web view or third-party chat SDK unless an outstanding, explicit technical reason exists. Keyboard avoidance, multiline composer (bounded height), insertion of images/files, accessible hit targets, selection/copy, clear timestamps, scroll-to-latest behavior that does **not** steal scroll position when the user is reading earlier history, and a visible send/stop control.

**State semantics:** `draft` → `uploading_attachments` → `sending` → `queued` → `streaming` → `completed`, plus `failed`/`interrupted`/`cancelled`. A message is `pending sync` only until server acknowledgment; assistant message shows generating text with an appropriate indicator. A `cancelled` generation cannot be rendered as a completed answer.

### 7.2 Conversation list screen

```text
┌─────────────────────────────────────────────┐
│ Chats                          [+ New Chat] │
│ Search conversations...                     │
│ ┌─────────────────────────────────────────┐ │
│ │ Research paper analysis         12:42  │ │
│ │ Here are the key findings ...           │ │
│ ├─────────────────────────────────────────┤ │
│ │ Tonight's planning              11:05  │ │
│ │ Your top priorities are ...             │ │
│ ├─────────────────────────────────────────┤ │
│ │ Image question                  Yesterday││
│ │ This appears to be ...                 ││
│ └─────────────────────────────────────────┘ │
└─────────────────────────────────────────────┘
```

Paginate; no loading the entire lifetime chat archive at once. Show clear empty state, start new chat, archive/rename after confirmation as appropriate. Support a stable conversation ID and preserve chat after app relaunch or backend restart.

### 7.3 Attachment tray

`[+]` opens a native context menu or sheet:

- **Photo Library** → `PhotosPicker` and thumbnails; prefer picker without unnecessary broad library permission.
- **Take Photo** → camera path with permission request and genuine capture UI; if simulator has no camera, show a clear limitation and support picker.
- **Choose File** → `.fileImporter` for PDF/text, security-scoped URL handling, copy source file to a controlled temporary sandbox location when required before permission scope ends.
- **Record Voice Note** → microphone permission requested on first use; visible duration/waveform or level meter; record/stop/cancel/review/send; avoid imaginary audio UI that cannot save playable audio.

Show per-attachment upload progress and error retry. Sending while an attachment upload is incomplete is disabled, or the app explicitly waits and displays state. If user removes an attachment before sending, clean up staging artifacts on server under controlled retention rules. Do not keep raw audio or images indefinitely in a global unencrypted cache.

### 7.4 Audio recording experience

```text
┌─────────────────────────────────────────────┐
│ Record a voice note                         │
│                                             │
│        ● REC          00:18                 │
│       ▂▃▅▇▃▂▅▆▂▂▃▅▂▅▃                    │
│                                             │
│  [Cancel]       [Stop]                      │
│                                             │
│ After stop:                                 │
│  [▶ Play] [Delete] [Transcribe] [Send]      │
└─────────────────────────────────────────────┘
```

Use documented `AVFAudio` APIs appropriate to the installed SDK, `NSMicrophoneUsageDescription`, interruption handling (calls/route changes), input permission denial, recording failure, file access and content duration limits. Avoid speaker/microphone audio-session conflicts. Voice messages may be sent as an audio artifact with associated transcript when available. Clearly label model-produced transcriptions as transcriptions and allow editing before treating them as instructions.

### 7.5 Chat visual and accessibility details

- Native iOS design tokens; use a restrained navy/teal accent and system semantic colors, dark/light support, clear contrast. No Perry Mason copyrighted imagery.
- Apply Dynamic Type, VoiceOver labels, reduced-motion preferences, 44-point interactive targets, accessibility hints for microphone/attachments/streaming and graceful long-document links.
- Do not animate every token with layout thrash. Throttle SwiftUI display updates as necessary for long streams while preserving exact canonical content.
- Show `Offline`, `AI provider not configured`, `Budget exhausted`, `Uploading`, `Transcribing` and `Interrupted` honestly.
- Settings → AI Status shows configured provider/model lane, server connectivity, remaining estimated budget and feature readiness, but **never displays a secret key**. Provider setup happens server-side, not in the iOS client.

## 8. Offline, interruptions and device behavior

- Preserve the Stage 1 device pairing and Keychain tokens. Refresh an expired access token once through the existing rotation protocol; prevent concurrent refresh races, and never create an infinite retry loop. A revoked device must lose access.
- A chat message entered while offline is saved as a durable local outbox item with a client UUID, timestamp and attachment references if possible; display `Waiting to send` until authenticated upload. Preserve stable IDs on retry to prevent duplicates.
- For new attachments, persist an accessible staged copy only where allowed; if the file permission expires or file disappears, show `Re-select file` rather than silently dropping it.
- Reconnection: check authoritative message/run status before trying a new generation. Use run/event replay `after` cursor; de-duplicate events. If provider generation finished while app was backgrounded, refresh canonical final answer on foreground. If run was interrupted server-side, show `Interrupted; retry` with a user-controlled action rather than auto-running a second paid call.
- If a network connection drops **after the server accepted a turn but before its 202 response reached the client**, resend with identical idempotency key and client event ID; fetch authoritative run instead of submitting a new turn.
- Do not promise background audio recording or continuous streaming when the OS suspends the app. Stop/finish safely if a session is interrupted; test actual iOS constraints.
- Use bounded persistent cache and well-defined storage eviction. Securely clear sensitive local caches on device revocation or sign-out without erasing server data by accident.

## 9. Failure-injection and automated tests (implement, do not merely list)

Use deterministic mock providers, a fake clock when relevant, temp blob storage, isolated test DB and mocked transport. Never spend money during CI. At minimum implement the feasible automated portions of these cases:

**Security / data isolation**

- B1-01 unauthenticated conversation list/messages/run stream denied.
- B1-02 owner cannot reference another owner's attachment/run (use synthetic second owner fixture despite single-owner production).
- B1-03 client-supplied `role=system` rejected; provider key never present in API response or normal logs.
- B1-04 path traversal in filename/storage key cannot escape private storage.
- B1-05 forged MIME/oversized payload rejected even if `Content-Length` is absent or false.
- B1-06 attachment content containing prompt-injection instructions cannot execute external/internal tools or reveal server secrets.
- B1-07 revoked device cannot stream or retrieve protected attachments.

**Persistence, idempotency, stream**

- B1-08 exact duplicate turn returns same `run_id` with one user message and one generation.
- B1-09 same idempotency key with different body returns conflict.
- B1-10 a streaming provider emits normalized ordered text/terminal events and persists canonical final text.
- B1-11 replay after sequence N yields only events N+1 onward, and client logic de-duplicates overlaps.
- B1-12 app disconnect does not produce duplicate paid generation; polling final status reconciles.
- B1-13 midstream provider error persists partial output as `interrupted`/`failed`, not `completed`.
- B1-14 cancellation is idempotent and cannot turn an already completed run into cancelled.
- B1-15 container or worker restart preserves completed messages; unfinished run state is recovered/marked accurately.
- B1-16 two simultaneous turn requests against the same idempotency key generate only once.

**AI and spending**

- B1-17 missing model key returns `provider_not_configured` and does not fabricate text.
- B1-18 wrong model capability (e.g. no vision) returns an explicit validation error; no silent fallback to expensive model.
- B1-19 atomic budget reserve under concurrent requests prevents exceeding configured known reservations.
- B1-20 provider 429/401/5xx/timeout mapped to safe retryable/nonretryable state.
- B1-21 token accounting records provider usage when present; estimated/unknown cost is labeled clearly.
- B1-22 long conversation context is truncated deterministically, with no cross-domain leakage.

**Attachments and media**

- B1-23 duplicate upload retry does not create duplicate artifacts; hash and byte count match.
- B1-24 image format, dimensions and provider capability validated before model request.
- B1-25 digital PDF page extraction preserves correct page references; scanned PDF marked `requires_ocr`.
- B1-26 corrupt/encrypted/oversized PDF fails safely without leaking text.
- B1-27 microphone denied and audio file missing/corrupt handled visibly in SwiftUI state tests where possible.
- B1-28 transcription unconfigured retains playable audio and never invents transcript.
- B1-29 audio transcription duplicate request does not double-bill; source references persist.

**Native app and regression**

- B1-30 SwiftUI simulator build passes on installed Xcode (or exact blocker documented).
- B1-31 Chat composer upload → message → streamed assistant response verified in a synthetic local integration demo.
- B1-32 dynamic type, VoiceOver labels, long messages, media preview and error states documented with actual screenshots/manual test matrix.
- B1-33 Stage 1 task CRUD and owner authentication tests remain passing.
- B1-34 no real paid provider request in automated tests or app previews.

For tests not feasible to automate (physical microphone/camera, device signing, live provider smoke test), produce exact manual test instructions and mark them **UNVERIFIED** until actually performed.

## 10. Implementation work order — execute sequentially

### Batch A — Baseline and real chat adapter (P0)

1. Inspect and record Gate A state, run tests and identify gaps.
2. Add provider settings and adapter, real provider integration, deterministic mock and capability checks.
3. Implement conversation/run persistence, migrations, accurate run state transitions and cost reservations.
4. Implement authenticated turn submission, worker generation, normalized event persistence and SSE endpoint.
5. Implement iOS streaming client, reconnection/replay, conversation list, chat history and stop/retry UI.
6. Run backend integration tests and compile iOS app. **Do not start Batch B if foundational stream correctness is unverified.**

### Batch B — Secure images and files (P1)

1. Private file storage + metadata, chunked upload limits, integrity checks and owner authorization.
2. PhotosPicker and fileImporter with attachment staging, thumbnails, progress/retry.
3. Provider vision assembly and image Q&A with verified capability and cost limits.
4. Local digital PDF parsing, segmented page references and document Q&A.
5. Run adversarial file tests, ingestion tests and iOS image/PDF UI checks.

### Batch C — Voice notes and transcription (P1)

1. Native audio recorder with permission, interruption handling, playback and UI states.
2. Audio artifact upload and transcription service adapter + async job status.
3. Voice → transcript → optionally submit/edit text → assistant response end-to-end (if credentials available).
4. Test permission denial, missing transcriber, corrupt audio, duplicate jobs and spending.

### Batch D — Product finish and verification (P0/P1)

1. Refine UI states, localization/timezone formatting, accessible controls and error copy.
2. Update docs/API/OpenAPI/requirements traceability, ADRs, secret setup, budget displays.
3. Verify local Docker Compose bring-up/migration, Python quality gates, Swift simulator build and synthetic E2E.
4. If an actual provider key is configured by the owner, perform **at most one short, owner-approved, capped live smoke test** and report actual model usage and cost. Do not create paid resources or activate a broad spend without explicit approval.
5. Verify free Personal Team real-device install if iPhone physically available; otherwise provide exact steps and mark unverified.

## 11. New documentation and developer UX requirements

Create/update:

- `docs/implementation/PROMPT_2_PLAN.md` — actual progress and changed components.
- `docs/implementation/PROMPT_2_TEST_REPORT.md` — test matrix above with **pass/fail/unverified**, command, result and evidence path.
- `docs/ai_provider_setup.md` — where to create key, enable billing, set a firm provider-side limit, choose a verified model and safely store the key in a server `.env`/secret manager.
- `docs/voice_and_media.md` — capture permissions, supported file types, sizes, provider dependencies, storage/deletion, non-OCR PDF limitations.
- `docs/chat_stream_protocol.md` — event schema, replay, dedupe, terminal semantics, reconnect and cancellation.
- `docs/decisions/ADR-0002-chat-streaming-and-media.md` — why chosen transport/persistence strategy fits a single-owner system.
- `.env.example` — placeholders only and explicit disabled feature flags.
- `README.md`, `docs/api.md`, `docs/threat_model.md`, `docs/build_report.md`, requirements traceability and `CLAUDE.md` as needed.

Store all generated design assets/snapshots under documented paths. Keep source code formatted, migrations consistent and existing application launch commands working. Do not add hand-written credentials, secret test fixtures or real user content to repository.

## 12. Objective definition of done

**P0 is DONE only if:**

- A user authenticated through existing pairing can open Della on an iPhone simulator (or actual phone when available), send a text message in a conversation, receive incremental **real or deliberately labeled mock** model output, and revisit the complete conversation after force quit and relaunch.
- With valid backend AI credentials configured, a **real provider adapter** can generate a response end-to-end; otherwise state explicitly that no live request was validated.
- Streaming event replay and idempotent submission have automated passing tests.
- API keys never appear in app or source control; auth, rate limits and budget accounting exist and are verified.
- Backend migrations, existing tasks, worker jobs and iOS compilation pass or blockers are explicitly documented with exact reproductions.

**P1 is DONE only if:**

- A selected photo can be uploaded and the configured vision-capable AI responds to its content with no fabricated claim that the image was processed if it was not.
- A digital text PDF can be uploaded and accurately queried, with actual page references.
- A recorded voice note can be played, persisted and transcribed **when a working transcriber is configured**; no provider key means a transparent disabled state.
- Malicious, unsupported and oversized attachments fail safely; repeated submissions do not duplicate paid calls.

Do not report Stage 2 as done because there are static SwiftUI mockups. An iOS screen that has not compiled is not verified. A successful provider HTTP acceptance alone is not evidence of a fully persisted response. A note uploaded to disk but not authenticated/processed is not a successful multimodal conversation.

## 13. End-of-session report — mandatory

Finish by printing a concise but precise **PROMPT 2 IMPLEMENTATION REPORT** with:

1. **Baseline status**: Gate A preflight and any repairs.
2. **Implemented**: exact changed modules, routes, migrations and screens.
3. **Verified**: actual executed commands, test counts and Swift simulator build result, with no invented passes.
4. **Live AI**: provider/model configured? live smoke actually executed? exact usage/cost if verified; otherwise explicitly **NOT VERIFIED**.
5. **Images/PDF/audio**: separate statuses (`functional`, `code only`, `mock only`, `blocked`, `not started`).
6. **Security**: auth, storage protection, log redaction, malicious upload defenses, tool approval and secret scan.
7. **Budget**: actual configured limits vs provider-side billing cap status, and any provider costs incurred.
8. **Manual owner steps**: only strictly necessary actions to test next (e.g. one AI API key in backend secret store, microphone permission, optional transcription key). Never request secrets to be pasted in the conversation.
9. **Limitations / outstanding work**: failed tests, platform restrictions, incomplete P1 items and risks.
10. **Proposed Prompt 3 boundary**: durable reminders, iOS local notifications, APNs registration/remote push when paid Apple signing is available, acknowledgment/snooze/escalation, external heartbeat and fault-injection.

**Important: implement the code, not just the description.** If time/context or tools constrain the session, leave the repository in a consistent, tested state at the strongest completed batch, document incomplete acceptance tests honestly and provide precise restart commands. Do not rewrite working Gate A systems or substitute untested demos for robust behavior.

# END PROMPT 2

---

## Owner-only usage instructions (not part of the pasted prompt)

1. Use **the same private repository** that Claude Code created or updated during Prompt 1. Ensure current changes are safely committed or otherwise backed up first.
2. Place this file at the repository root beside the two master blueprints and Prompt 1.
3. Open Terminal, `cd` to that repository and run `claude`.
4. Paste only the text between `BEGIN PROMPT 2` and `END PROMPT 2`, or tell Claude Code to read this file and execute the delimited instructions.
5. A live chat provider requires **one server-side API key** (Anthropic or OpenAI) plus an explicitly configured model ID. Claude Code should direct the owner to a local secret store/ignored `.env`, not ask for the key in chat. A separate transcription provider may be required for voice-to-text.
6. Stay on the free Apple development account for this stage. Full APNs remote push is intentionally deferred to Prompt 3.
7. At the end, require the generated `docs/implementation/PROMPT_2_TEST_REPORT.md`. If P0 is not verified, do not move to Prompt 3.

### Official implementation references (reviewed December 2026; revalidate on use)

- Anthropic Messages API: https://platform.claude.com/docs/en/api/http/messages
- Anthropic streaming: https://platform.claude.com/docs/en/build-with-claude/streaming
- Anthropic vision: https://platform.claude.com/docs/en/build-with-claude/vision
- OpenAI Responses API: https://platform.openai.com/docs/api-reference/responses
- OpenAI speech-to-text: https://platform.openai.com/docs/guides/speech-to-text
- Apple PhotosPicker: https://developer.apple.com/documentation/photosui/photospicker
- Apple audio recorder: https://developer.apple.com/documentation/avfaudio/avaudiorecorder
- Apple microphone permission: https://developer.apple.com/documentation/avfaudio/avaudioapplication
- Apple SwiftUI file importer: https://developer.apple.com/documentation/swiftui/view/fileimporter(ispresented:allowedcontenttypes:allowsmultipleselection:oncompletion:)

**Scope rationale:** Prompt 2 turns the iOS shell into a real, recoverable, multimodal AI messaging application. Reminder reliability, notification entitlements, broader integrations and deep personal memory are separate engineering milestones; combining them all in one coding prompt would make meaningful testing and debugging much harder.
