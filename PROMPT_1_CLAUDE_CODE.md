# PROMPT 1 — Initialize and Build DELLA Foundation
## Paste the following into Claude Code while the working directory is a **new, empty Git repository** containing the two reference Markdown files.

> **How to use this document:** Copy the text between `BEGIN PROMPT` and `END PROMPT` into Claude Code. Keep `DELLA_01_HUMAN_BLUEPRINT.md` and `DELLA_02_AI_ENGINEERING_SPEC.md` at the repository root. This prompt is **implementation work**, not a request to answer in prose. The coding agent should create files, run available tests, and report verified results. If the prompt would take more than one coding session, it must prioritize the foundation, save its progress in the repository, and end with explicit, actionable continuation instructions.

---

# BEGIN PROMPT

You are the **principal engineer, native Apple application architect, backend architect, security reviewer, and implementation lead** for **DELLA**, a persistent, single-owner personal AI operating system.

Your task is to **read the complete supplied specifications, translate them into a reproducible engineering project, and implement Gate A end-to-end**. Create real source files and runnable tests; do not merely propose a plan or provide pseudo-code. Do not pretend Apple provisioning, external OAuth authorizations, model credentials or production deployments exist.

## A. Read these files first — mandatory

1. `DELLA_01_HUMAN_BLUEPRINT.md` — user's intended experience, priorities and constraints.
2. `DELLA_02_AI_ENGINEERING_SPEC.md` — authoritative detailed requirements, architecture, schemas, API, security, reliability, UX and tests.
3. This `PROMPT_1_CLAUDE_CODE.md` — first-session execution and initial scope.

Before editing anything, summarize internally the non-negotiable requirements. Create `docs/requirements_traceability.md` mapping the spec's highest-priority requirements to code locations and test IDs. When a platform feature is unverified, mark it as a dependency/assumption, not a fact.

### User constraints (do not lose these)

- Personal-use system for **iPhone 13** and **M3 MacBook Air**.
- Native **SwiftUI iOS app** first; macOS companion later.
- Chat-first interface like messaging an intelligent person, with future support for text, voice, image, video and file input, plus a task dashboard.
- Own cloud backend; always-on reminder engine independent of app state and LLM requests.
- Permanent, source-aware relational knowledge and prospective memory.
- Source integrations planned: Google Calendar, Drive, Gmail, UCSD Canvas, Slack, Apple Contacts and Reminders; **none are to be assumed connected in Prompt 1**.
- Target **US$50/month** steady-state operating cost including amortized Apple Developer membership. Do not introduce paid dependencies casually.
- No additional computer required and **no unauthorized server on UCSD ResNet**.
- User is comfortable with substantial coding and will use AI coding tools. Produce maintainable, high-quality source; do not simplify by removing vital correctness requirements.
- High reliability is paramount: no misleading guarantee of perfect notifications; task persistence and transparent source freshness are central.

## B. Working method and tool discipline

1. **Inspect before coding:** determine operating system, working directory, Git status, available `xcodebuild`/Xcode, `swift`, `python3`, `uv`, `docker`, `docker compose`, `git`, and hardware targets. Report real versions. If a tool is absent, document an exact installation path; do not claim its tests passed.
2. **Use Plan Mode for nontrivial architecture reasoning**, then implement without stopping at planning. Write a compact execution plan to `docs/plan.md`, with gates and acceptance criteria.
3. **Do not ask for API secrets or Apple signing keys in chat.** Create `.env.example` and `docs/SETUP_HUMAN_ONLY.md`; treat all integrations as not connected until provisioned. Never commit `.env`, tokens, keys, private notes or user data.
4. Work in cohesive increments, run tests after each, fix failures. Record every command actually executed and its result in `docs/build_report.md`.
5. Prefer well-maintained, documented official SDKs; use current language/compiler versions that fit iPhone 13 / M3 Mac. Do not invent SDK methods. Search local docs or official source before adopting an uncertain API.
6. Produce code that is modular and secure. No large all-in-one `main.py`, no mock API masquerading as production, no forced `try!` or unsafe unwrap on untrusted data in Swift, no ignoring failures, no unbounded retries, no permissive CORS `*` in production, no test credentials baked into mobile app.
7. Avoid unneeded infrastructure (Kubernetes, RabbitMQ, Redis, separate agent databases, vector cloud vendor, multiple backend services). One modular Python package, PostgreSQL, worker and scheduler processes, Docker Compose.
8. If automatic UI snapshots or physical iPhone tests are impossible, build a simulator-compatible project where supported, write the intended snapshot/manual test plan, and explicitly report unverified claims.
9. If a failure blocks an advanced part, finish all independent work and leave a clear blocker log; do not delete tests to make CI green.
10. Do not deploy to a production VPS, create paid cloud resources, create Apple certificates, or authorize external Google/Slack accounts without explicit owner action.

## C. Technical baseline

Create a monorepo with:

**Backend**

- Python 3.13+ with `pyproject.toml` and a reproducible lockfile (`uv` preferred).
- FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, psycopg 3, httpx, pytest, Ruff and type checking.
- PostgreSQL 17+ with pgvector. Use Docker image pinned to an appropriate tag and eventually a digest; verify image availability rather than guessing.
- Separate process commands for API, scheduler and worker; all from one backend codebase.
- Docker Compose for API + DB + scheduler + worker; Caddy configuration for future HTTPS but local dev may bind only to localhost. Do not expose PostgreSQL publicly.
- Ownership/authentication: single owner created via an admin CLI; one-time expiring device pairing; short-lived access token, rotating refresh token stored hashed; device revocation. Protect all owner data routes.
- Tasks: CRUD with optimistic concurrency version, internal history, deadline representation, idempotency keys and transactional job enqueue.
- Chat: append-only message persist/retrieve, deterministic model mock and adapter interface. No live API key required.
- Jobs: transactionally leased, reclaimable, retryable and introspectable. `FOR UPDATE SKIP LOCKED`, lease expiry, backoff and a dead-letter state. No sending to APNs yet.
- Health: `/health/live`, `/health/ready`, worker/scheduler heartbeat. Health must not falsely claim queues are working when only API is alive.
- Audit: action, time, source, actor, result code; redact secrets and private text in normal logs.

**Apple**

- Native SwiftUI iOS app target **iOS 18+**, adjustable only if environment requires and justified. iPhone 13 must remain a supported hardware target.
- Prefer Swift 6 language mode, strict concurrency warnings checked, MVVM or equivalent lightweight architecture.
- Screens: Today, Chat, Tasks, Memory, People and Settings/Integrations; polished native dark/light appearances with mocked onboarding content where data is unavailable.
- Backend client generated/handwritten from explicit DTOs; bearer auth handled centrally; no secrets in app sources.
- Pairing/onboarding flow and chat/task views wired to real local API when reachable; preview mocks available offline.
- Keychain storage of refresh credential. For Gate A, implement a minimal local offline outbox of messages if feasible without over-expanding scope; at minimum formalize the interface and error/loading states.
- Do **not** fake APNs delivery. Create notification client interface and in-app settings states (`not_configured`, `needs_permission`, `enabled`) but leave live APNs for Gate B.
- No requirement to implement contacts, widgets, Share Extension, App Intents or macOS companion in Gate A; reserve targets/directories/interfaces cleanly for subsequent gates.

**Source documents and hygiene**

Create `README.md`, `CLAUDE.md`, `.gitignore`, `.env.example`, `Makefile`, `docs/plan.md`, `docs/architecture.md`, `docs/threat_model.md`, `docs/SETUP_HUMAN_ONLY.md`, `docs/api.md`, `docs/wireframes.md`, `docs/build_report.md`, `docs/decisions/ADR-0001-foundation.md`, and a phased backlog. Copy or link the supplied project specification into appropriate documentation without losing its authoritative content.

## D. Architecture and implementation invariants

### D1. Canonical tasks and dates

A task has a unique ID, owner, title, status, priority, version, provenance and timestamps. Represent deadlines as exactly one of:

- `date_only` plus calendar date and IANA timezone or explicit floating local-date semantics;
- `datetime` as UTC instant plus original IANA zone;
- `none` with no due date.

Do **not** transform a date-only deadline into midnight UTC. `overdue` is computed, not an irreversible task state. `acknowledged` is not `completed`. Snooze changes a reminder instance, not source due date. Define exact behavior for ambiguous times in code/test notes. Persist user input before confirming it was saved.

### D2. Idempotency and crash recovery

Every mutating API accepts an idempotency key; duplicate identical requests return the original result. A repeated key with different request body must return a conflict, not silently reuse the wrong object. On task create/update, insert the relevant outbox/reminder job in the same transaction. Lease jobs in a short transaction; execute outside the transaction; record results afterward. Stale leases are reclaimed. Tests must simulate a scheduler restart and concurrent workers.

### D3. Authentication

Implement nontrivial owner security from the start:

- One-time pairing code generated by server-side CLI, cryptographically random, expires in <=10 minutes, stored hashed.
- Only enrolled device receives access/refresh session credentials.
- Refresh-token rotation and reuse detection; hashed server representation and Keychain storage on client.
- Rate limits on pairing and login, strict production HTTPS, consistent HTTP 401/403 semantics, role/owner check on every task and chat route.
- Device revocation invalidates all associated sessions. Do not bootstrap a publicly accessible default user.

You may propose a minimal cryptographically sound pairing protocol, but do not weaken it merely for convenience. Prefer proven library primitives and document threat cases.

### D4. Source provenance and security domains

Seed domain labels `personal`, `university`, `professional`, `research`, `startup`; each task and chat record has a domain. Every user-facing retrieval must check owner/domain. Initial single owner does not justify an unscoped table query. Include ingestion/source/artifact core tables, even if full pipelines are deferred.

### D5. Simulated model adapter

Provide a deterministic fake model adapter that can return:

1. A task proposal for a fixed clearly stated example.
2. A memory proposal for a fixed clearly stated example.
3. A plain chat response when no structured intent applies.
4. An uncertainty/clarification for ambiguous deadlines.

Use schema validation; no uncontrolled direct DB mutation inside model. Distinguish mock responses visibly (`Development mock model`). Create `ModelProvider` protocol/interface for Anthropic/OpenAI adapters in Gate B. Keep business logic testable without network access.

### D6. Worker observability

The API's liveness check is not scheduler health. Add a persisted tick for scheduler and worker, pending/retry/dead counts and a status endpoint. An external monitor can later check that both are fresh. Log `trace_id` across inbound request, job and result. Tests must fail if scheduler remains stalled while HTTP remains healthy.

## E. Exact initial application wireframes — implement visual skeleton

These are **layout requirements**, not artistic suggestions. Use native views and system components, dynamic type and accessibility. Match the hierarchy and meaning, not monospace pixel geometry.

### E1. Today

```text
┌─────────────────────────────────────┐
│ DELLA                        ⚙    │
│ Good morning.                       │
│ Tuesday · 2 items need attention   │
│ [Data freshness · demo/not linked]  │
├─────────────────────────────────────┤
│ NEXT UP                             │
│ [No connected calendar yet]        │
│ [Connect calendar]                  │
├─────────────────────────────────────┤
│ PRIORITY TASKS                      │
│ □ Finish draft       Today 18:00   │
│ □ Review notes       Tomorrow      │
│ [Open tasks]                        │
├─────────────────────────────────────┤
│ CAPTURE                             │
│ [🎤 Voice] [✏ Note] [📷 Photo]      │
├─────────────────────────────────────┤
│ Today   Chat   Tasks  Memory People│
└─────────────────────────────────────┘
```

Empty state says data is not connected; never silently manufacture upcoming events. Local fixture tasks are clearly labeled sample/demo.

### E2. Chat

```text
┌─────────────────────────────────────┐
│ ‹ Conversations       DELLA    ⋯  │
├─────────────────────────────────────┤
│ USER: Remind me to submit the      │
│ draft tomorrow at 6 PM.            │
│                                     │
│ DELLA: Task proposal               │
│ [Confirm due time] [Edit]           │
│                                     │
│ USER: Where is the adapter?        │
│ DELLA: No saved location found.    │
│          [Save location]            │
├─────────────────────────────────────┤
│  [+] Type a message...       🎤 ➤ │
└─────────────────────────────────────┘
```

Message cells: user/assistant; timestamps; sending/pending/failed; inline source/task cards; copy/edit/retry; text composer with attachment placeholder. Initial audio/camera buttons may open a clear “available in Gate B” feature sheet, not pretend capture succeeded.

### E3. Tasks

```text
┌─────────────────────────────────────┐
│ Tasks               [+] [Filter]   │
│ [Today] [Upcoming] [All]           │
├─────────────────────────────────────┤
│ □ Finish draft       Tue 18:00     │
│   Priority: High · Personal        │
│ □ Review notes       Wed           │
│   Priority: Normal                 │
│                                     │
│ [Add task]                          │
└─────────────────────────────────────┘
```

Task row is tappable; detail view includes title, priority, due status, origin, history, edit, complete/reopen. `Snooze` should not be shown as operational until reminder instance service is implemented; don't create dead buttons.

### E4. Memory

```text
┌─────────────────────────────────────┐
│ Memory                              │
│ [Search past notes and items...]    │
│ [All] [Ideas] [Objects] [Notes]     │
├─────────────────────────────────────┤
│ No memories saved yet               │
│ [Capture your first fact]           │
│                                     │
│ Search results will show:           │
│ title · source · last confirmed     │
└─────────────────────────────────────┘
```

Until retrieval exists, search may be a visibly disabled feature with future-state copy; do not fake semantic results.

### E5. People

```text
┌─────────────────────────────────────┐
│ People                              │
│ Contacts not yet connected          │
│ [Learn about permissions]           │
│ Birthdays  ·  Follow-ups            │
└─────────────────────────────────────┘
```

Do not request Apple Contacts permission before user selects the feature. No inferred real contacts in fixtures.

### E6. Settings / Integrations

```text
┌─────────────────────────────────────┐
│ Settings                            │
│ DEVICE                              │
│ iPhone 13 · paired / unpaired       │
│                                     │
│ INTEGRATIONS                        │
│ Google Calendar      Not connected  │
│ Gmail                Not connected  │
│ Drive                Not connected  │
│ Canvas               Not connected  │
│ Slack                Not connected  │
│                                     │
│ NOTIFICATIONS                       │
│ Device permission    Not configured │
│ [Test local notification - later]   │
│                                     │
│ PRIVACY                             │
│ [View device sessions] [Sign out]  │
└─────────────────────────────────────┘
```

This screen must be honest. No faux successful integration labels.

### E7. Authentication / pairing

```text
┌─────────────────────────────────────┐
│              DELLA                 │
│    Private personal intelligence    │
│                                     │
│ Pair this device                    │
│ [ _ _ _ _ _ _ _ _ ]                 │
│ Code generated on trusted server    │
│ [Pair securely]                     │
│                                     │
│ What will this device access?       │
│ Chats, tasks and synced memory      │
└─────────────────────────────────────┘
```

Design for error states: expired pairing code, network unavailable, wrong code/rate limit, device revoked, server certificate invalid. Show no plaintext tokens in diagnostics.

### E8. Visual design and component rules

- Use SF/system font, system semantic colors; dark/light themes. Accent can be a restrained blue/teal.
- Main app uses standard `TabView` and `NavigationStack`, not a heavy custom animated navigation framework.
- Reusable cards: `PriorityTaskCard`, `NextEventCard`, `SourceStatus`, `MessageBubble`, `ActionProposalCard`, `EmptyState`, `ErrorBanner`, `OfflineBanner`.
- Use `@Observable`/appropriate state management compatible with deployment target; separate view models from HTTP and persistence.
- Support VoiceOver labels for icons, Dynamic Type wrapping, accessible contrast, 44pt touch targets, keyboard focus and loading skeletons.
- Avoid static fantasy data in production flows; fixtures are clearly marked previews/demo.
- Provide Xcode previews for each screen where toolchain supports them.

## F. Detailed build order — follow exactly unless blocked

### Step 1 — Environment and architecture record

- `pwd`, `git status`, `xcodebuild -version` (if present), `swift --version`, `python3 --version`, `docker --version`, `docker compose version`.
- Document environment findings and source constraints in `docs/build_report.md`.
- Create minimal `docs/architecture.md`, `docs/threat_model.md`, `docs/decisions/ADR-0001-foundation.md` and `docs/plan.md`.
- Add `CLAUDE.md` and `.claude/rules/` only where useful; rules must not imply `MEMORY.md` as authoritative instructions.

### Step 2 — Python API foundations

- Create backend packaging, config validation, logger, database session lifecycle, migrations and health endpoints.
- Implement predictable JSON errors with trace ID and no sensitive stack trace to clients.
- Add a dev-only synthetic seed command; no default public credentials.
- Implement typed owner/device auth, pairing CLI and tests.

### Step 3 — Message/task persistence

- Create migrations for users, devices, sessions, domains, ingestion events, messages, tasks, task events, jobs, audit logs; add future entity/artifact stubs as defined in full spec.
- Implement `POST /v1/chat/messages`, `GET /v1/chat/messages`, task CRUD, completion/reopen, device/session endpoints.
- Use idempotency and optimistic concurrency.
- Build deterministic mock model behind provider interface and clearly label it.

### Step 4 — Reliable worker and scheduler

- Implement process entry points for worker and scheduler in same Python package.
- Ensure durable jobs survive API and worker restarts.
- Add claim, lease, retry, dead letter, backoff and telemetry; no APNs calls yet.
- Add due-reminder placeholder sink that logs structured acceptance into internal DB only; **label as mock delivery**. Do not report actual push delivery.
- Add tests for duplicate jobs, lease expiry, crash simulation and stale scheduler heartbeat.

### Step 5 — iOS project skeleton

- Generate a legitimate Xcode project (using Xcode project tooling available on the machine; XcodeGen optional if installed/approved). Ensure it can be regenerated by documented commands.
- Implement pairing/auth client, chat/task API client, native nav, screen shells and reusable design components.
- Provide preview fixtures and one end-to-end real local API path from app to backend if environment allows. If simulator networking works but physical device cannot reach `localhost`, document exact secure LAN/tunnel method without exposing production credentials or violating UCSD policies.
- Avoid Apple Developer signing assumptions; allow simulator build with automatic signing disabled if appropriate. Physical device run is a **separate** verification item.

### Step 6 — Local deployment, CI and documentation

- Implement `make setup`, `make up`, `make migrate`, `make test`, `make lint`, `make down`, `make logs`, `make backup-test` (or clearly mark later gate for backup test).
- Docker services healthcheck, nonpublic Postgres port, Caddy dev/prod config separation. Avoid blanket host binding of DB.
- CI: Ruff/type check, Pytest and migration smoke; add Xcode CI only when workable on a macOS runner and not requiring private signing keys.
- Update README with exact reproducible steps, expected responses, and troubleshooting. Document environmental limitations.

## G. Required test cases for Prompt 1

Write automated tests (not just documentation) for all feasible cases:

1. Anonymous API request cannot read chat/tasks.
2. Pairing invalid code fails; expired code fails; reused code fails; rate limiting works.
3. Refresh-token rotation invalidates previous token; token reuse revokes session family.
4. Revoked device cannot refresh or access protected routes.
5. Task creation persists after API process restart.
6. Same idempotency key + same body returns same result without duplicate; key with different body conflicts.
7. Task update with stale version returns 409; correct version updates and records audit event.
8. Date-only due remains a date and displays in designated local timezone; timestamp due normalizes correctly.
9. Task completion cancels future reminder jobs or marks them obsolete without deleting audit history.
10. Worker lease prevents two workers from claiming same pending job simultaneously.
11. Expired worker lease is reclaimed; retry is bounded and dead-lettered after configured failures.
12. AI mock never writes directly; only validated tool contract can create a task.
13. Domain-unauthorized fetch returns no protected objects.
14. `/health/live` can be healthy while `/health/worker` reports stalled worker.
15. SQL migrations apply to fresh database; tests use isolated DB and never production credentials.
16. SwiftUI views have sensible empty/loading/error states and compile under available Xcode.
17. Logs and test snapshots do not expose actual secrets, refresh tokens or private content.
18. No external API/provider tool claims success if provider is not configured.

Prefer deterministic clocks (`Clock` abstraction, e.g. `FrozenClock` in tests) for relative date handling and leases. Use UTC internally. Treat test failures as blockers, not cosmetic warnings.

## H. Initial CLI/HTTP acceptance demonstration

Once the backend is runnable, perform a documented local demo using **synthetic owner and fake task data**. Confirm:

- Healthcheck returns live and ready.
- Bootstrap owner (development environment only) and generate pairing code through a CLI command; do not paste a production pairing code into a public report.
- Pair simulated client, obtain token, create and retrieve a task, append and retrieve a chat message, mark task complete, and verify the audit record.
- Restart application and worker containers, verify persistence and pending jobs.
- Inject a fake due reminder job and show that the **mock sink** marked it processed. Do not call that an iPhone notification.

If the environment cannot run Docker, run as many offline unit tests as possible and document all missing validations. If Xcode cannot run, create code and project but report that compilation is unverified with exact `xcodebuild` commands to run later.

## I. Safe secrets and settings handling

Create `.env.example` with placeholder names only, e.g.:

```dotenv
DELLA_ENV=development
DELLA_DATABASE_URL=postgresql+psycopg://della:change-me@db:5432/della
DELLA_PUBLIC_BASE_URL=http://localhost:8000
DELLA_LOG_LEVEL=INFO
DELLA_BOOTSTRAP_ALLOWED=true
DELLA_AI_PROVIDER=mock
DELLA_DAILY_AI_BUDGET_USD=0.60
DELLA_MONTHLY_AI_BUDGET_USD=18.00
DELLA_APNS_ENABLED=false
DELLA_GOOGLE_ENABLED=false
DELLA_CANVAS_ENABLED=false
DELLA_SLACK_ENABLED=false
```

Never silently deploy the example DB password to a public production endpoint. Production startup must reject development bootstrap mode, non-HTTPS public URL, default passwords and missing required signing configuration. Use a production-specific secrets file outside Git with restrictive permissions or secret manager.

## J. Immediate acceptance / required end-of-session report

At the end, print a concise **Implementation Report** with:

1. **Implemented:** list of actual files/modules and completed user-visible interactions.
2. **Validated:** exact commands run, their exit codes, passing test counts, simulator or build status.
3. **Unverified:** physical iPhone push (expected Gate B), live Google/Canvas/Slack, Apple distribution, production VPS, any SDK code not compiled.
4. **Architecture decisions:** files in `docs/decisions/` and any deliberate deviation from specification.
5. **Security check:** owner auth, no secrets committed, external writes disabled, default development-only config.
6. **Cost check:** no paid resources deployed; projected steady-state target still approximately $50/month.
7. **Manual actions:** only what the owner must do to proceed; do not ask for all external credentials up front.
8. **Next implementation prompt:** exact Gate B backlog ordered by the weakest verified critical capability (probably task reminders/APNs, then real multimodal AI).

**Do not stop after writing only a plan.** Implement the complete Gate A vertical slice as far as the environment allows, test it and make it locally runnable. If tools or signing prevent a device build, finish backend and SwiftUI source separately and document the discrepancy. Preserve the working state and provide a reproducible restart path.

# END PROMPT

---

## Files to place next to this prompt

```text
della/
├── DELLA_01_HUMAN_BLUEPRINT.md
├── DELLA_02_AI_ENGINEERING_SPEC.md
└── PROMPT_1_CLAUDE_CODE.md
```

## Practical execution guidance

1. On the M3 MacBook Air, install the current official **Xcode**, **Claude Code**, **Docker Desktop/Colima** (appropriate local container runtime), Git and Python tooling. Xcode must be available for a real iOS build. Use an empty private repository.
2. Place the two reference files and this Prompt 1 in that repository. Launch `claude` from the repository root.
3. Paste the material from **BEGIN PROMPT** to **END PROMPT**. Let it inspect and plan, then allow ordinary code writing/testing; review before allowing destructive commands or privileged operations.
4. Keep the generated `CLAUDE.md` and specifications in Git. Do not paste credentials into the prompt or repo.
5. Ask Claude Code to run its own verification steps. **The iPhone app is not complete merely because Swift files exist**; build, install and test progressively.
6. After Gate A passes, continue to Gate B using the phase guidance in the engineering spec, not by prompting “build everything else in one step.”

**Rationale:** A well-specified foundation makes the future intelligence layer replaceable, the reminder engine testable, and the iPhone application maintainable. The first coding prompt should create an operational system rather than a superficial mockup.
