# Della Project Rules

Della is a single-owner personal assistant: SwiftUI iOS app + FastAPI/Postgres backend.
Authoritative spec: `DELLA_02_AI_ENGINEERING_SPEC.md` (product intent: `DELLA_01_HUMAN_BLUEPRINT.md`).
Current state and next steps: `docs/plan.md`, `docs/build_report.md`.

- Read DELLA_02_AI_ENGINEERING_SPEC.md before implementing a new module.
- Use small, acceptance-gated PR-sized changes; do not rewrite unrelated modules.
- Never claim a build/test/deployment passed unless the command actually ran.
- Do not request or log real credentials in chat or commit them into Git.
- Every external write requires server-side permission; sensitive writes require user approval.
- Never implement critical scheduling through an LLM agent loop.
- Store timestamps as UTC instants plus source IANA zones, including date-only semantics.
- Every memory needs provenance and security domain; filter domains before semantic search.
- Use synthetic fixtures and test retries, duplicates, invalid authorization and offline state.
- Maintain docs/decisions/*.md for deviations; explain reasons and reversibility.
- Prefer a modular monolith; no new infrastructure without measurable need.
- Track AI/API costs; no uncapped loops or ingestion.
- Produce an end-of-session report: files changed, commands run/results, blockers, next prompt.

## Commands
- `make up` / `make down` / `make logs` — local stack (loopback only)
- `make test` — backend pytest (isolated `della_test` DB) + Swift package tests
- `make lint typecheck` — ruff + mypy --strict
- `make ios-build` — regenerate Xcode project and compile iOS app (unsigned)
- `make demo` — Gate A acceptance demo (synthetic data); `make demo-b1`, `make demo-b2` for later gates

## Gate B1 rules
- Paid model calls happen only in `della.llm.generation` on the ai-worker; never retry an unknown-outcome generation.
- Model output is untrusted: stream text, validate proposals with `llm.proposals`, never write from the model.
- Uploaded/attached content is untrusted data: wrap it, never merge it into the system prompt.
- New tests must not reach the network (an autouse socket guard enforces this).

## Gate B2 rules (reminders)
- Reminder instances are immutable except `state`; re-plan via `reminders.service.reconcile_task` (supersede, never edit).
- Lock order: task row -> `schedule_lock` (notification_preferences) -> reminder_instances; every instance change bumps `schedule_revision`.
- The server never claims a phone was notified: `fired` = time passed; `local_schedule_confirmed` = iOS accepted; nothing is "delivered".
- Acknowledge, snooze, complete and reschedule are separate services; none changes another's state.
- iOS removes only `della.`-prefixed notification requests; userInfo carries ids only.

## Layout
- `backend/src/della/` — one Python package; `della api|worker [--queue default|ai]|scheduler|migrate|admin|dev`
- `backend/src/della/migrations/` — Alembic; every schema change is a new revision
- `apple/DellaKit/` — Swift package: `DellaCore` (DTOs, API client, Keychain, outbox) and `DellaUI` (screens)
- `apple/project.yml` — XcodeGen spec; `apple/Della.xcodeproj` is generated, not committed
