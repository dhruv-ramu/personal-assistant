# Prompt 3 (Gate B2) plan — tasks, reminders, local notifications, Today

Branch `gate-b2-reminders`, stacked on `gate-b1-chat-media`.

## Baseline (verified 2026-12-21 before editing)
121 backend tests and 26 Swift tests passing; iOS simulator build and XCUITest passing (Gate B1).
Docker image rebuild still blocked (see PROMPT_2_DEFERRED #7); stack run with `uv` processes.

## Reused vs added
| Existing (kept) | Gate B2 change |
|---|---|
| `tasks` (due kinds, version, events, idempotency, If-Match) | + `reminder_policy`, `remind_at`, `notifications_muted`, `due_source_text`; priority labels over the 0–4 ints |
| `reminder_instances` (one per task) | + domain, offset, parent, snooze count, policy/version, schedule revision, new states/kinds; partial unique live index |
| `notification_attempts` | + device, request id, revision; `local_iphone` channel; `not_configured`/`local_schedule_*` states |
| Postgres job queue, leases, reclaim, dead letters, heartbeats | unchanged mechanics; `reminder.fire` rewritten to re-check and never claim delivery |
| Chat proposals (`/v1/chat/proposals/{id}/confirm`) | proposal carries `due_source_text`/`reminder_policy`; confirm returns reminders |
| — | new: `reminder_policies`, `notification_preferences` (also the owner schedule lock), `notification_schedule_revisions`, `notification_interactions`, `device_notification_settings` |

No parallel scheduler, task table or notification authority was created.

## Interfaces
See docs/api.md "Gate B2 additions", ADR-0003, docs/notifications.md.

## Migration
`0004` (additive): new tables; new nullable columns; check-constraint swaps; backfills
(`reminder_instances.domain_id` from tasks; existing timed tasks → `at_deadline`, date-only →
`date_only_morning`, preserving Gate A behaviour). Append-only triggers on interactions and revision
log. Downgrade is development-only (drops Gate B2 history; documented in the revision).

## Slice order (as executed)
1. Policies + pure planner (fixed-clock unit tests) → 2. transactional reconcile/supersede, schedule
lock, revisions → 3. worker no-op/fire semantics → 4. acknowledge/snooze interactions → 5. schedule,
receipts, status, health → 6. settings/policies/preview/briefing APIs → 7. iOS coordinator, action
queue, delegate, deep links → 8. Today, Tasks, editor, detail, Notifications settings, proposal card →
9. tests, simulator UI test, demo script, docs.

## Risks and how they were handled
| Risk | Handling |
|---|---|
| Deadlock between task edits, settings re-plans and interactions | Fixed lock order: task → schedule lock → instances |
| Stale jobs alerting after edits | Jobs re-check instance state; supersede instead of edit |
| Out-of-order schedule responses on the phone | Serialized syncs + monotonic applied revision |
| Overclaiming delivery | No server-side "sent"; receipts confirmed from iOS pending list |
| Surprise notifications | Date-only alerts off by default; check-ins not implemented and labelled |
| Prepared-statement edge case in `ON CONFLICT … WHERE` | Literal predicate + regression test (found in the simulator run) |

## Status
All P0 items implemented and tested on the simulator. Physical iPhone run, APNs and everything that
needs keys are listed in `PROMPT_4_CLAUDE_CODE.md`.
