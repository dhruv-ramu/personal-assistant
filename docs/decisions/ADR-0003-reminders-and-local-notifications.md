# ADR-0003: Reminders, deadline semantics and local iPhone notifications (Gate B2)

Status: accepted (2026-12-21). Reversible unless noted.

## 1. Local notifications first; APNs optional and not built
The free Apple Personal Team cannot use the Push Notifications entitlement, so the alert channel in
this gate is **iOS local notifications** scheduled by the app from a server-authored schedule
(`GET /v1/notifications/schedule`). The server never claims to have notified a phone:
- `reminder.fire` only marks that a reminder's time passed on the server (`fired`).
- With `DELLA_APNS_ENABLED=true` it records `channel=apns, state=not_configured` (no adapter
  exists). Production config rejects `DELLA_APNS_ENABLED=true` and `DELLA_NOTIFICATION_SINK=mock`.
- A device receipt (`POST /v1/notifications/client-receipts`) records
  `local_schedule_confirmed` = "iOS accepted the pending request", never "displayed".
Consequence (documented in Settings and the runbook): a reminder created while the phone is offline
reaches it only at the next sync. Reversible: an APNs adapter can be added behind the same
`notification_attempts` table with an explicit primary/backup dedup policy (see PROMPT_4).

## 2. Date-only deadlines stay dates
`due_kind=date` stores `due_date` (+ optional IANA zone); `due_at` is NULL. A date-only reminder is a
separate notification time chosen by policy (`date_only_morning`, default 09:00), and is **off by
default** (`date_only_none`) so nothing fires unexpectedly. Overdue = the next calendar day in the
deadline's own zone (or the home zone when floating). The API accepts `date_only` as an alias of
`date`; responses keep `date` for backward compatibility with Gate A clients.

## 3. DST policy
Wall-clock input without an offset is resolved in the given zone. Nonexistent local times (spring
forward) → 422 `nonexistent_local_time`; ambiguous times (fall back) → 422 `ambiguous_local_time`
unless the client sends an explicit offset. Python's `fold` is never allowed to decide silently.
Reminder *notification* times computed by Della (e.g. 09:00 on a DST-change day) shift forward out
of a gap and take the first instant of an overlap; that never changes a deadline.

## 4. Policies, planning and caps
Templates (owner-editable offsets, minutes before a timed deadline): `none`, `minimal` (30),
`standard` (1440, 60), `high_attention` (2880, 1440, 120, 30 + one follow-up 15 min later if not
acknowledged), `at_deadline` (0; Gate A behaviour, assigned to pre-existing tasks by migration 0004).
Default for new timed tasks: `standard`. Planning is a pure function (`reminders/planner.py`):
past offsets are skipped (reported, never replayed as a burst); quiet hours defer to the window end
or suppress (high priority may be set to `allow`); a deferral landing after the deadline is dropped;
per-task (6) and per-owner (40) daily caps. Escalation follow-ups are **pre-planned instances**
linked to their parent (so they work offline from the phone's local schedule) and are cancelled when
the parent is acknowledged/snoozed or the task changes. Recurrence is not implemented (UI says
"Coming later").

## 5. Transactions, identity, revisions
Every change to reminder instances runs in the task's transaction, takes the owner's *schedule
lock* (`notification_preferences` row, `FOR UPDATE`; lock order task → schedule → instances) and
bumps `schedule_revision`. Instances are immutable apart from state; a new plan supersedes old rows
instead of editing them, so `della.rem.<reminder uuid>` is a stable, collision-resistant local
request id. (Prompt 3 suggested including the revision in the id; with immutable instances that
would only force needless re-registration, so the revision travels in `userInfo` instead.)
Fire jobs re-check state at execution, so stale jobs end as audited no-ops.

## 6. Bounded device schedule
At most `DELLA_REMINDER_MAX_LOCAL_PENDING` (48, below iOS's practical per-app limit) requests,
within a 21-day horizon, selected identically on server and client: up to 8 slots reserved for
high priority (earliest first), the rest by fire time, ties by reminder id. The response separates
`pending_in_horizon`, `pending_beyond_horizon` and `selected_for_device`.

## 7. Client reconciliation and offline actions
The app diffs `getPendingNotificationRequests` against the schedule and only removes ids with Della
prefixes. Syncs are serialized and a schedule older than the last applied revision is ignored.
Acknowledge/snooze/complete/create go through a persisted action queue (one entry per client event
id, deduped per reminder) separate from the chat outbox but with the same rules. Offline snooze adds
one provisional local alert `della.psnooze.<reminder>` (same id on duplicate callbacks), removed once
the server's snooze appears in the schedule.

## 8. Lock-screen privacy
`redact_on_lock_screen` defaults to **on**: titles become "Della reminder" until the app is opened.
Restricted domains are always redacted. `userInfo` carries ids only.
