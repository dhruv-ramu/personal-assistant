# ADR-0001: Gate A foundation choices

Status: accepted (2026-12-21). Reversible unless noted.

| Decision | Choice | Why | Reversibility |
|---|---|---|---|
| Name | **Della**, replacing "JARVIS" throughout the specs | Owner request | Rename only |
| Primary keys | UUIDv4 (`uuid4`) | stdlib on Python 3.13; ordering is by `created_at`/`seq`, not by id | New tables may adopt v7 later |
| Access tokens | Opaque random tokens, SHA-256 hashed, looked up per request (not JWT) | Immediate revocation; one DB lookup is trivial at single-user scale | Swap to signed tokens behind `auth.deps` |
| Pairing protocol | CLI code (HMAC at rest) + server challenge; **no device-key proof yet** | Spec allows a documented simplification. Code entropy, TTL, single use, attempt caps and rate limits bound guessing | Add Secure Enclave key + signed challenge in Gate B/C without changing endpoints |
| Rate limiting | Postgres table (`rate_limit_events`) | Survives restarts, shared by processes, no Redis | — |
| Job queue | Postgres `jobs` with leases; jobs table doubles as transactional outbox | Spec §3; one less table and process | A separate `outbox` table can be added when external fan-out exists |
| Sync vs async DB | Sync SQLAlchemy + psycopg3; FastAPI runs sync routes in a threadpool | Simpler transactions and testing; load is one user | Async later if profiling demands |
| Reminder policy (Gate A) | One reminder at due instant; date-only at 09:00 local (`DELLA_DATE_ONLY_REMINDER_TIME`) | Smallest correct ledger; priority profiles are Gate B | Additive |
| DST policy | Wall-clock input in a gap or overlap is **rejected** (422) for due times; reminder planning shifts gaps forward and takes the earlier instant in overlaps | Never guess a user's deadline; reminders must still fire | Could offer `fold` hint |
| Migrations location | Inside the package (`della/migrations`) | `della migrate` works from the image; readiness compares against head | — |
| Apple project | XcodeGen `project.yml` + local Swift package `DellaKit`; `.xcodeproj` not committed | Reviewable diffs; package code builds/tests without Xcode | Commit the project if XcodeGen is dropped |
| Local cache (spec §3 GRDB vs SwiftData) | **Deferred**. Gate A uses a JSON-file outbox behind `MessageOutbox` | Avoid choosing before the Gate C sync design | Protocol stays stable |
| Tests | Real Postgres (no SQLite substitute), FrozenClock, isolated `*_test` DB enforced by conftest | Leases, SKIP LOCKED and triggers need real Postgres | — |
| Postgres image | `pgvector/pgvector:pg17` pinned by digest (PostgreSQL 17.12, pgvector 1.0.0) | Spec §3 | Bump digest deliberately |

## Deviations from the spec
- `outbox`, `approvals`, `reminder_rules`, `source_cursors`, `source_subscriptions`, `agent_runs`,
  `tool_invocations`, `contact_profiles` etc. are **not created yet**; they arrive with the gate that
  uses them. Created now: identity, domains, grants, sessions, ingestion events, artifacts, entities,
  memories, messages, tasks, task events, reminder instances, notification attempts, jobs, dead
  letters, heartbeats, audit logs, external accounts.
- `GET /v1/notifications/status` is an addition so the app can show honest notification state.
