# ADR-0009: Chat, task, Mac and iPhone feature batch

Status: accepted (2026-12-22). Migration 0014. Each item is reversible.

## Chat
- **Search** (`GET /v1/chat/thread/search`): case-insensitive substring over the owner's messages
  in device domains (LIKE wildcards escaped). No new index: single owner, small volume.
- **Pins** (`messages.pinned_at`) and **tapbacks** (`messages.reaction`, one per message, like
  Messages). Message bodies stay append-only; these are owner-side metadata.
- **Tapbacks that act**, both explicit owner actions through existing tool paths:
  👍 on an open proposal = Confirm; ✅ on a message linked to a task (`messages.ref_task_id`,
  set on overdue nudges) = complete that task at its current version (the apps ask first).
- **Editing tasks by talking**: new `propose_task_update` tool → `TaskUpdateProposal`. The model
  sees up to 25 open tasks *from the conversation's domain only* with ids (bounded to 3,000
  chars). At finalize the proposal is bound to a real open task in that domain (else dropped) and
  pinned to its version; confirming applies it with If-Match semantics (409 if the task changed,
  never overwrites). Mark-done can't be combined with other changes.
- **Weekly review**: Sunday 18:00 home time, rule-written (ADR-0007 rules), on by default.

## Tasks
- **Projects**: free-form label (`tasks.project`, ≤80 chars, whitespace-normalized) with
  `GET /v1/tasks/projects` and a `project` list filter. No project table until needed.
- **Subtasks**: one level (`tasks.parent_task_id`), same domain, no cycles; detail includes them.
- **Habits**: `is_habit` on a repeating task; streaks are derived from the series (on-time
  completion = completed on/before its local date; a missed open occurrence resets to 0).
- **Location reminders**: `tasks.location_reminder` {label, lat, lon, radius 50-2000 m,
  arrive|leave}. iPhone schedules `UNLocationNotificationTrigger`s on-device (max 20, ids
  `della.loc.<task>`); location is never read by Della or uploaded. "While Using" permission is
  requested only when the owner first picks a place (Apple Maps search, no key).

## Mac
- Global hotkey ⌃⌥Space (Carbon `RegisterEventHotKey`: no Accessibility permission, sandbox-safe)
  opens a floating capture panel; toggle in Settings. Services menu: "Send to Della" and
  "Add as Della Task" for selected text in any app.

## iPhone
- Live Activity for the next timed task (due within 12 h or overdue ≤6 h), started/updated
  locally from the synced cache (no push), titles hidden when lock-screen details are hidden;
  toggle in Settings.
- Siri: Ask Della (reads the reply, metered AI call), What's next, Mark next done (asks to
  confirm), Brief, Snooze latest reminder (15 min), Habits, Message Della — plus the existing two.

## Found while testing
- A 👍 that confirmed a proposal was reverted by an ORM refresh before flush (a second 👍 would
  have created a duplicate task); fixed and covered by a test.
- Debug UI tests could start paired after `-uitest-reset` (a late credential write from the
  previous test process); reset launches now clear credentials again at startup.
