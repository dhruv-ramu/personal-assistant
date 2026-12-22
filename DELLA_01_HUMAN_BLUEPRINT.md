# DELLA — Personal AI Operating System
## Owner's Blueprint · v1.0 · 21 December 2026

> **Decision:** Build a **native SwiftUI iPhone application**, a **macOS companion**, and a **small always-on cloud backend**. The app is the primary communication channel; PostgreSQL is the long-lived memory; a deterministic scheduler handles deadlines and alerts. No local server on UCSD ResNet.
>
> **Budget:** Approximately **US$50/month inclusive of the Apple Developer Program's amortized US$99/year**; $100 in optional hardware is **not** recommended for the first release.
>
> **Document relationship:** This document explains what will be built and why. `DELLA_02_AI_ENGINEERING_SPEC.md` contains implementation contracts, data schema, APIs, reliability and security requirements. `PROMPT_1_CLAUDE_CODE.md` is the exact first prompt for the coding agent.

---

## 1. The product in one page

DELLA must become a **single trusted inbox for anything worth remembering or doing**. It should feel like messaging a person, while also providing the reliability of a task manager, the retrieval power of a knowledge base, and the proactive reasoning of a personal chief of staff.

**Input:** typed messages, dictated thoughts, long voice notes, photographs, screenshots, scans, PDFs, web links, shared files and short videos. In later phases, authorized Google Calendar, Gmail, Drive, Contacts, Canvas, Slack, Apple Reminders and selected local Mac files.

**Output:** direct answers with source references; task and calendar suggestions; drafts; meeting briefings; daily and weekly digests; push notifications; actionable reminders; contact follow-ups; proactive links between old information and upcoming events.

**Critical distinction:** The language model does not schedule reminders, assert delivery, store canonical facts or decide what accounts it may access. It proposes structured operations. Independently tested software validates, persists, schedules and audits them.

### Five promises

1. **Capture anywhere:** Open the iPhone app or share into DELLA within seconds; capture offline and sync later.
2. **One task ledger:** All deadlines and commitments converge into one ordered view, with traceable origin and progress state.
3. **Memory that ages correctly:** Every factual record has a source, time and confidence; corrections supersede earlier information.
4. **Useful proactivity:** Trigger contextual suggestions only when a new event makes an old note relevant, not by repeatedly resurfacing random memories.
5. **Trust through boundaries:** Personal, university, consulting, startup and research information must not be mixed across permission domains.

**What cannot be guaranteed:** No device can guarantee that every notification will be displayed or read; iOS Focus settings, connectivity, outages and missing source permissions remain real constraints. DELLA therefore uses redundancy, escalation and visible connector-health warnings rather than claiming an impossible 100% guarantee.

## 2. Daily-life scenarios and expected experience

### Morning briefing

At a configured time, DELLA generates an easy-to-skim briefing: first meeting, hard deadlines within seven days, two or three priority tasks, urgent messages requiring action, outstanding follow-ups, preparation needed for meetings and data-source warnings. The briefing separates **confirmed facts** from **AI recommendations**. A missed morning notification is available in the app, not silently discarded.

### A voice note while walking

Message: “I should ask the clinical operations team about site-startup delays next time we speak.” DELLA transcribes the audio, preserves the recording, extracts an `intention` whose trigger is a matching future meeting, links it to the relevant project, and confirms what was stored. When a relevant calendar event is created, DELLA adds the note to the meeting briefing rather than arbitrarily scheduling a fixed-time reminder.

### A deadline appears in Canvas

If permitted institutional integration is functioning, DELLA detects the assignment, deduplicates it against any calendar invitation or email announcement, stores the exact Canvas due time and source URL, and creates preparation suggestions. If the due time changes, it updates the task and alert plan. If Canvas authentication fails or synchronization becomes stale, the app raises a **source-health alert**. It does not falsely assert that all assignments are current.

### A contact's birthday

DELLA imports a consented birthday from Apple Contacts or Google Contacts (including records without a birth year), generates a reminder, and offers an appropriate message draft informed by the contact relationship. **It never sends the greeting automatically without authorization.** Where a birthday source conflicts, DELLA asks which value is authoritative.

### Physical inventory

Message plus photo: “The spare USB-C adapter is now in my blue travel pouch.” DELLA records the object, location hierarchy, original photo, timestamp and observation provenance. “Where did I last put it?” returns the last reported location, not an unsupported real-time claim.

### Meeting protection

For an important 2:00 PM meeting, DELLA can set a preparation reminder, a departure reminder if travel information is available, and final pre-meeting notifications. The owner can acknowledge the alert, snooze it or mark preparation complete. **Acknowledged is not the same as done.** When the calendar source stops syncing, DELLA shows a visible warning.

### A long PDF or screenshot

The user shares a research paper or email screenshot with “remember this and connect it to my CRO work.” DELLA stores the original in permitted storage, extracts searchable text with page or time references, identifies the relevant project, and proposes structured memories. Questions must return citations back to the original document; copied text is not treated as independent verified fact.

## 3. Architecture at a glance

```text
  iPhone 13 (SwiftUI)                    M3 MacBook Air (SwiftUI / menu bar)
  Chat / Capture / Today /             Quick capture / Files / Research /
  Tasks / People / Memory / Settings    Notifications / Dashboard
                \                         /
                 \       HTTPS/TLS       /
                  v                     v
              +-----------------------------+
              | DELLA FastAPI Cloud API    |
              | Owner auth, devices, policy |
              | ingestion, chat, tools      |
              +---------------+-------------+
                              |
          +-------------------+--------------------+
          |                   |                    |
     PostgreSQL         Durable scheduler     Model adapters
     + pgvector         and notification      (cheap / capable /
     + full-text        workers               optional private)
     + provenance       APNs & local backup   Budget controls
          |                   |                    |
          +-------------------+--------------------+
                              |
                       Connectors (scoped)
               Google / Canvas / Slack / Apple
                              |
                Encrypted offsite backup +
               independent external monitoring
```

**The cloud server remains awake when both Apple devices are turned off.** The iPhone also schedules a bounded set of local reminders for important near-term obligations as a partial fallback. Apple BackgroundTasks are opportunistic, not a substitute for an always-on scheduler.

## 4. Primary application experience

### Five bottom navigation destinations on iPhone

| Tab | Purpose | Primary actions |
|---|---|---|
| **Today** | A command center for current obligations | Start focus, acknowledge alert, open meeting brief |
| **Chat** | Main conversational interaction | Type, speak, attach, ask, command, retrieve |
| **Tasks** | Canonical obligations and progress | Finish, snooze reminder, reschedule work block, filter |
| **Memory** | Search all authorized information | Search, browse entities, inspect evidence, correct |
| **People** | Personal contact intelligence | Birthdays, follow-ups, interaction timeline, draft |

Persistent global `+ Capture` access should be visible from Today and Chat. On iOS, the system Share extension and App Intents provide capture without opening the full app.

### Core wireframe: iPhone Today

```text
┌──────────────────────────────────┐
│  DELLA          Tue 12 Jan   ⚙  │
│  Good morning.                   │
│  2 urgent · 5 scheduled          │
├──────────────────────────────────┤
│  NEXT UP                         │
│  09:00  Client prep call         │
│  [Prepare] [Directions]          │
├──────────────────────────────────┤
│  NEEDS ATTENTION                 │
│  ! Assignment due tomorrow       │
│  ! Proposal awaiting response    │
│  [Review all 2]                  │
├──────────────────────────────────┤
│  TOP PRIORITIES                  │
│  □ Review 12-page briefing       │
│  □ Problem set (90 min)          │
│  □ Follow up with Contact A      │
├──────────────────────────────────┤
│  DELLA NOTICED                  │
│  Your stored CRO idea may relate │
│  to Thursday's meeting. [Open]  │
├──────────────────────────────────┤
│ Today   Chat   Tasks Memory People│
└──────────────────────────────────┘
```

### Core wireframe: iPhone Chat

```text
┌──────────────────────────────────┐
│  ‹ Chats       DELLA        ⋯  │
├──────────────────────────────────┤
│   You: Remember the spare key is │
│   in the top drawer.              │
│                                  │
│   DELLA: Saved as spatial       │
│   memory. [View] [Correct]       │
│                                  │
│   You: What is due Friday?       │
│                                  │
│   DELLA: Two known deadlines.   │
│   1. Econ quiz [Canvas source]   │
│   2. Proposal [Email source]     │
│   Sync health: 5 min ago         │
├──────────────────────────────────┤
│  +   Message DELLA        🎤 ➤ │
└──────────────────────────────────┘
```

Wireframes for task detail, contacts, memory search, source evidence, notifications, onboarding, settings, and Mac menu bar are in the AI engineering specification and Prompt 1.

### Design direction

The app should feel like a premium, quiet productivity tool rather than a fictional science-fiction control panel. Use native Apple typography, strong hierarchy, dark/light mode, restrained blue or teal accents, generous spacing and an obvious distinction between **facts, drafts and recommendations**. Avoid overwhelming dashboards. Support Dynamic Type, VoiceOver, Reduce Motion, accessible touch targets and an offline-state indicator.

## 5. Deadline protection and accountability

**Target:** Never allow a known critical task to disappear silently. This is more defensible than claiming zero missed meetings.

The task model distinguishes `source_due_at` (external authoritative deadline), `work_session_start`, `reminder_at`, `acknowledged_at`, and `completed_at`. These are not interchangeable.

Suggested default alert profiles (fully configurable):

| Priority | Advance preparation | Near deadline | Follow-up |
|---|---|---|---|
| Low | 1 day | Due time | Dashboard only |
| Normal | 1 day / 2 h | 30 min | Unresolved reminder |
| High | 2 days / 1 day / 2 h | 30 min / 10 min | Acknowledgment check + alternative notification |
| Critical | 7 days / 2 days / 1 day | 2 h / 30 min / 10 min | Escalation; optional paid SMS |

**Reminder engine contract:** persist jobs transactionally; claim with leases; retry transient failures; maintain a deduplication key; distinguish `queued`, `submitted_to_apns`, `failed`, `acknowledged` and `completed`. A 200 from APNs is not proof the human saw a notification. Unacknowledged critical alerts remain in the Today screen and may trigger a backup path.

**Phone fallback:** pre-schedule local reminders for a bounded rolling window of high-priority deadlines. The app refreshes this schedule after foreground synchronization and opportunistic background activity. Stale offline alerts are possible if deadlines change while the phone cannot synchronize; each alert should open the current server-backed task.

**Calendar backup:** optionally mirror important hard deadlines into a designated DELLA Google Calendar, so Google's reminders function as a partially independent channel. Never overwrite original Canvas or university assignment deadlines.

**Accountability:** a check-in asks for evidence of progress; a blocked task prompts a revised work plan; overdue work remains visible. Completion is user-confirmed or source-verified, not guessed by AI.

## 6. The personal memory system

The system combines four storage ideas, each serving a different purpose:

- **Canonical relational facts**: people, events, tasks, projects, locations, commitments, birthdays, dates, states.
- **Original artifacts**: scanned documents, voice notes, images, videos, PDF files, emails and links, with retention and permissions.
- **Searchable text and embeddings**: semantic retrieval for questions and similar ideas, with lexical fallback and source filters.
- **Temporal links**: provenance, confidence, source timestamps, supersession and relationships across entities.

**Never use a vector database alone as authoritative memory.** A retrieved passage is evidence; an extracted task has a schema; a person's birthday is a structured date; the source record is always traceable.

### Memory categories

| Kind | Example |
|---|---|
| Semantic | Company operates in clinical trial software |
| Episodic | Discussion on 18 December; follow-up was promised |
| Procedural | How to prepare a market landscape review |
| Prospective | Ask about recruitment costs at the next CRO meeting |
| Spatial | Passport folder last reported in upper cabinet |
| Decision | Why a particular option was chosen, what assumptions were made |

**Memory confidence:** `user-confirmed`, `source-extracted`, `inferred`, `conflicted`, `outdated`. Do not convert model inference into user-confirmed fact.

**Retention:** keep minimal source metadata for restricted domains; allow per-project limits and deletion. Expired and revoked-source content must not remain quietly searchable.

## 7. Contacts and personal CRM

One person may appear in Apple Contacts, Google People, Gmail, Slack and calendar attendees. The application creates an internal person ID and retains platform-specific references; it must **never automatically merge two contacts on name alone**. Use matching confidence and a review queue for ambiguous identities.

Each person record can include birthday (month/day with optional year), current employer with dated evidence, contact method, last interaction, related projects, introduction chain, previous conversation summaries, commitments, reach-out cadence and a `do_not_contact` setting.

Push suggestions should be discrete. A birthday reminder is deterministic; a networking suggestion requires new verified context and an interaction history. The app may draft outreach but cannot send it without explicit approval.

## 8. Data integrations and rollout order

| Integration | Phase | Technical reality |
|---|---|---|
| iPhone camera, mic, Photos, files | 1 | Native permission prompts, sandboxed files |
| Apple Push Notification service (APNs) | 2 | Developer membership, device token registration, token-authenticated HTTP/2 provider |
| Google Calendar | 3 | OAuth, incremental synchronization, expiring watch channels, 410 recovery |
| Apple Contacts | 3 | Contacts permission can be limited; merge cautiously |
| Apple Calendar/Reminders | 3–4 | EventKit permissions; avoid duplicate Google Calendar events if both APIs see the same calendar |
| Google Drive | 4 | Prefer per-file `drive.file`; full-drive access invokes stronger policy constraints |
| Gmail | 4, policy gate | Broad Gmail read scopes are restricted; verify personal-use exception and security assessment implications before enabling |
| UCSD Canvas | 4, access gate | Institutional policy / developer key / permissible personal access must be established; fallback to course calendar feed and emails |
| Slack | 4, workspace gate | Token and scope limitations, workspace authorization, app rate limits |
| Mac local folder indexing | 5 | User-selected folders; local companion sends only explicitly approved information |

**A notable 2026 integration risk:** Google's OAuth apps in `Testing` mode commonly issue refresh tokens expiring after seven days for nontrivial scopes. This is unsuitable for the promise of persistent calendar coverage. Production-mode configuration, any applicable personal-use exception, scope restrictions, and admin approval must be checked before treating a Google connector as reliable.

## 9. Privacy boundaries

Start with five **security domains**: `personal`, `university`, `professional`, `research`, `startup`. Within a domain, a record can have `private`, `restricted`, or `shareable` classification. A search request filters authorized domains at the database layer **before semantic ranking**.

Raw documents and emails are untrusted input, not instructions. They cannot request tool calls, grant permissions, change system policy, or persuade DELLA to send information externally. AI may suggest an action, but a deterministic policy decides whether to permit it.

Use an **action approval ladder**:

| Type | Default |
|---|---|
| Read authorized source | Allowed |
| Summarize or classify within domain | Allowed |
| Create internal draft or task | Allowed, with undo |
| Create an external calendar event | Confirmation initially |
| Send email / change shared document | Explicit confirmation |
| Transfer money / submit legal or academic work / destructive delete | Not automated in v1 |

Do not ingest patient-identifiable or contractually restricted content unless the deployment is separately reviewed and approved for that material. Confidential data may require processing restrictions beyond ordinary consumer AI services.

## 10. Hosting and campus network

**Primary:** 2 shared vCPU / 4 GB RAM Linux VPS, with 40–80 GB local disk, HTTPS, firewall, encrypted backups and an external uptime check. High-volume video and complex model inference happen off-server using controlled paid APIs.

**Do not host a public or private DELLA server on UCSD ResNet without authorization.** UCSD's Acceptable Use Policy expressly prohibits operation of unauthorized servers and unauthorized networking equipment and describes a wireless-only residential network. The optional Mac companion initiates outbound HTTPS to the cloud and does not accept inbound internet requests.

**No extra device at first.** The M3 MacBook Air already provides the best local processing environment. Reconsider a used mini-PC only if a specific, permitted local task needs continuous local processing and there is an approved network connection.

## 11. Price ceiling and model usage

| Category | Budget/month (US$) |
|---|---:|
| Cost-optimized VPS, including estimated IP fees | 12.00 |
| AI inference, transcription and embeddings | 18.00 |
| Offsite backups and media storage | 4.00 |
| Domain, monitoring and small contingency | 5.00 |
| Apple Developer Program ($99/year amortized) | 8.25 |
| **Target** | **47.25** |

This is a **target allocation**, not a live quote. Tax, media-heavy workflows, model pricing, server region and optional SMS can exceed $50. Coding-assistant subscription/API costs used during development are **not included**. Validate costs in vendor consoles before purchase and enable provider budgets and alerts.

Route simple extraction and classification to a cost-efficient model (e.g., a contemporary Claude Haiku-class model); route difficult research to a more capable model (e.g., Sonnet-class); reserve premium reasoning for explicit user requests. Keep model IDs and prices configurable: published model catalogs can change.

Never spend LLM tokens on jobs better handled by code, such as birthday date arithmetic, recurring reminders, duplicate IDs or deadline sorting.

## 12. Realistic availability and service-level objectives

**Engineering targets**, not guarantees:

- Single-user app available 24/7 subject to external dependencies; target 99.5% monthly API uptime after stabilization.
- Persist a user-created reminder before confirming creation.
- Job scheduler wakes at least every 15 seconds; due-job initiation objective within 60 seconds of scheduled time while the server is healthy.
- External monitoring detects an unavailable API within roughly 5 minutes on free monitoring tiers; a paid tier may improve this.
- Connector freshness visible in-app. Calendar connector becomes `warning` when overdue; critical connector failures produce an alert independent of the affected connector.
- Daily encrypted backup; weekly automated restore test; disaster recovery instructions documented.
- All failed AI, media and connector jobs become retryable and/or inspectable; no silent disappearance.

User-facing wording is important: `Sent to APNs` is not `Delivered on iPhone`; `I found no more deadlines` is not `There are no more deadlines` when Canvas is stale.

## 13. Build plan — gates, not speculative dates

### Gate A: Foundational runnable system

A reproducible repository, Docker Compose server, database migrations, owner device pairing, simple SwiftUI app shell, mocked model provider, health endpoints and automated tests. A message captured on phone survives a backend restart and appears in history. No external Google credentials required.

### Gate B: Actually useful daily assistant

Real model provider adapter, voice transcription, image/PDF capture, tasks, reminders, local notifications and APNs push. User can create/complete/snooze tasks, and restart/failure tests verify persisted reminders. This is the first phase worth using daily.

### Gate C: Cross-device personal memory

Memory store, search, original-source citations, contacts, offline capture and macOS interface. The phone and Mac show the same canonical state after sync.

### Gate D: Connected productivity

Calendar and Contacts first; Drive/Gmail/Canvas/Slack only after permissions are validated. Daily brief and source health dashboard. No platform access is assumed; failed authorizations have documented fallbacks.

### Gate E: Proactive chief of staff

Prospective memory, meeting prep, bounded research agents, follow-up suggestions, personal routines and process optimization. Begin with conservative recommendation thresholds and tune from user feedback.

### Gate F: Production hardening and maintenance

Offsite restore drills, unauthorized-access tests, token rotation, rate-limit simulations, iOS notification reliability tests, provider outages, cost alerts, recovery runbooks, distribution review and observability.

## 14. What the owner must set up manually

The coding agent can build the code and prepare configuration; it **cannot** securely invent or obtain credentials. The owner will need to perform these actions in the applicable consoles:

1. Install current Xcode and its command-line tools on the M3 MacBook Air; confirm the physical iPhone 13 is available for testing.
2. Create a private Git repository; never commit `.env`, `.p8` signing keys, OAuth refresh tokens, credentials or private data.
3. Register for the Apple Developer Program once APNs / durable on-device use is needed; create bundle IDs, App Group, APNs key and registered device as appropriate.
4. Provision an affordable VPS and domain, SSH-key access, firewall and offsite backup bucket.
5. Create model API billing credentials with a hard spending limit.
6. Register Google OAuth projects and permitted scopes; inspect any university account administrator restrictions.
7. Request or verify Canvas API access; do not bypass Canvas or UCSD policy.
8. Configure Slack only for approved workspaces/channels; do not treat personal access as blanket authorization to copy company data.
9. Enable notifications and any Time Sensitive options on the iPhone; configure a backup Google Calendar alert if useful.
10. Run a disaster-recovery drill and test a real reminder while the Mac is turned off.

## 15. What Prompt 1 should achieve

Prompt 1 is intentionally **not** “build the entire finished DELLA in one response.” That instruction encourages architecture drift, invented integration results and brittle code. It should tell Claude Code to **read the complete engineering specification, inspect the machine, create a concrete execution plan, then implement and test Gate A**. It must leave the repository in a reproducible, inspectable state, report exactly what passed and did not pass, and identify the next prompt needed for Gate B.

Deliverables expected from the first coding session:

- `CLAUDE.md` with permanent engineering constraints.
- Repository scaffold, make targets, `README.md`, `.env.example` and Docker Compose.
- FastAPI backend with owner pairing, device sessions, persistent message history and task CRUD.
- PostgreSQL + migrations + source/event/audit primitives.
- A deterministic simulated agent, with safe model-provider interfaces for later.
- SwiftUI iOS shell and accessible visual screens matching initial wireframes.
- A running local integration test suite and build report.
- No actual account connectivity or live sending without explicit configuration.

## 16. Principal risks and how to reduce them

| Risk | Mitigation |
|---|---|
| Missing deadlines due to broken source sync | Connector freshness SLAs, explicit error states, alternate calendar feeds, user review |
| Missed push notification | Local schedule, native calendar backup, unacknowledged escalation, external watchdog |
| OAuth verification or university policy blocker | Least-privilege scopes, staged integrations, policy-gated fallbacks |
| AI hallucination | Structured models, evidence links, confidence states, deterministic date handling |
| Data leakage across projects | Mandatory security-domain filters and approval policies |
| Prompt injection via PDFs/emails | Treat retrieved text as untrusted data; never as tool-policy instructions |
| Duplicate tasks / reminders | Idempotency keys, external IDs, reconciliation and unique constraints |
| Excessive AI costs | Model routing, hard spend budgets, queue limits, caching and summarization |
| Apple distribution / entitlement problems | Xcode install first, TestFlight only for testing, keep alternative deployment path |
| Agent coding drift | Small acceptance-gated milestones, tests, CLAUDE.md, decision log |

## 17. Decisions already made versus decisions to validate

**Set now:** native SwiftUI interface; FastAPI modular monolith; PostgreSQL + pgvector; durable DB-backed scheduler; cloud VPS; no campus-hosted server; default manual approval for external writes; no core dependence on one AI model; restrained native UI.

**Check during implementation:** exact installed iOS/macOS versions; current Xcode and Swift toolchain; chosen VPS instance price/region; eligible Apple app distribution and APNs provisioning; Google OAuth policy for this personal use case; UCSD Canvas developer key permissions; Slack workspace approval; practical native notification performance.

## 18. Verified source register (checked 21 December 2026)

**Apple**
- Apple Developer Program and enrollment: https://developer.apple.com/programs/ and https://developer.apple.com/help/account/membership/program-enrollment/
- Free Personal Team limits: https://developer.apple.com/help/account/basics/about-your-developer-account/
- TestFlight (90 days): https://developer.apple.com/help/app-store-connect/test-a-beta-version/testflight-overview/
- Unlisted distribution (App Review): https://developer.apple.com/support/unlisted-app-distribution/
- Notifications and APNs: https://developer.apple.com/documentation/usernotifications/ and https://developer.apple.com/documentation/usernotifications/sending-notification-requests-to-apns
- Time Sensitive and Critical Alert limits: https://developer.apple.com/documentation/usernotifications/unnotificationinterruptionlevel/timesensitive and https://developer.apple.com/design/human-interface-guidelines/managing-notifications
- Background tasks: https://developer.apple.com/documentation/backgroundtasks
- App Intents, widgets, Live Activities, contacts, calendars: https://developer.apple.com/documentation/appintents ; https://developer.apple.com/documentation/widgetkit ; https://developer.apple.com/documentation/activitykit ; https://developer.apple.com/documentation/contacts ; https://developer.apple.com/documentation/eventkit

**Google, university and workspace**
- OAuth refresh token lifecycle: https://developers.google.com/identity/protocols/oauth2
- Google verification/personal-use exceptions: https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification
- Gmail restricted scopes: https://developers.google.com/workspace/gmail/api/auth/scopes
- Calendar sync: https://developers.google.com/workspace/calendar/api/guides/sync
- Gmail push and watch renewal: https://developers.google.com/workspace/gmail/api/guides/push
- Drive change log: https://developers.google.com/workspace/drive/api/guides/manage-changes
- Google People sync: https://developers.google.com/people/api/rest/v1/people.connections/list
- Canvas developer keys and OAuth: https://canvas.instructure.com/doc/api/file.developer_keys.html and https://canvas.instructure.com/doc/api/file.oauth.html
- Slack Events API and limitations: https://docs.slack.dev/apis/events-api/ and https://docs.slack.dev/apis/web-api/rate-limits/
- UCSD ResNet AUP: https://resnet.ucsd.edu/general/aup.html

**Agent tooling, infrastructure and models**
- Claude Code customization: https://claude.com/resources/articles/steering-claude-code-skills-hooks-rules-subagents-and-more
- Claude Code docs: https://code.claude.com/docs/en/overview
- Anthropic models and current pricing: https://platform.claude.com/docs/en/models/overview
- OpenAI API pricing: https://developers.openai.com/api/docs/pricing
- pgvector: https://github.com/pgvector/pgvector
- Hetzner Cloud: https://www.hetzner.com/cloud/cost-optimized/
- Backblaze B2: https://www.backblaze.com/cloud-storage/pricing
- UptimeRobot free monitors: https://help.uptimerobot.com/en/articles/11604710-who-should-use-uptimerobot-s-free-plan

**Source cautions:** Vendor documentation is authoritative for capabilities but changes. The $50 budget is an estimate rather than a live checkout quote. Institution-specific access must be verified independently. The engineering specification lists integration fallback procedures.
