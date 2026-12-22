# ADR-0007: Della writes first — rule-written messages in the thread

Status: accepted (2026-12-22). Reversible (turn off in Settings › Notifications › Messages from
Della; or drop the scheduler hook).

## Decision
The scheduler (`della.domain.proactive.run_due`, every tick) posts into the owner's one thread:
- **Morning brief** (default on, 08:00 home time): due today, overdue, count for the week.
- **Evening wrap-up** (default off, 20:00): done today and what is still open.
- **Overdue nudges** (default on): a timed task 30+ minutes past due (so it never lands on top of
  the reminder at the due time), within the last 24 hours, at most 3 a day.

## Rules
- **No model calls.** Text is produced by code from the owner's tasks; `model_provider =
  "della.rules"` and the apps label it "Automatic · from your tasks". Zero AI cost. Nothing is
  written except the message (spec: never schedule critical things through an LLM loop).
- **Exactly once.** `proactive_posts` has a unique `(owner_id, key)` (e.g. `brief:2027-01-05`,
  `nudge:<task>:<due>`); the insert and the message share one transaction, so a crash posts
  nothing and the next tick posts once (fault-injection test).
- **Quiet hours win.** Nothing is posted inside the owner's quiet window; a brief that would be
  more than 3 hours late (server asleep) is skipped rather than sent at lunchtime.
- **Personal domain only.** The thread lives in the personal domain, so only personal tasks are
  read; other domains never appear in it.
- Delivery to devices uses ADR-0006 (Mac banners via polling; iPhone banners while open; no APNs).
