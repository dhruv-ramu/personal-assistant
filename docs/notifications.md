# Reminders and notifications — runbook (Gate B2)

## What fires an alert today
Only **local notifications** that the Della app registered on the iPhone. The server decides which
reminders should exist; the phone registers them and reports back. There is no remote push (APNs).

```
task change ──► server plans reminder_instances (one transaction, revision++)
                     │
phone sync ◄── GET /v1/notifications/schedule (≤48 items, 21 days)
   │  diff vs iOS pending requests → add/remove (Della ids only)
   └─► POST /v1/notifications/client-receipts  ("iOS accepted these")
iOS fires the alert at fire_at ──► tap / Acknowledge / Snooze 15m / Open Task
   └─► action queue (persisted) ──► POST /v1/reminders/{id}/acknowledge|snooze
```

The phone syncs on launch, foreground, pull-to-refresh, "Sync notifications now", after any task
change, after a permission change and when the network comes back. Background refresh is not used
for timing; iOS decides when (if ever) to run it.

## Truth table
| Scenario | What happens |
|---|---|
| Alert already registered on the phone, Della closed | iOS can show it (subject to Focus, notification settings) |
| Phone offline, alert already registered | It still fires; Acknowledge/Snooze are queued and sent later |
| Task created on the server while the phone is offline | Saved server-side; **no alert on the phone until it syncs** |
| Mac running the server sleeps | Server scheduler pauses; alerts already on the phone still fire |
| Notification permission denied | Tasks work; no alerts; Today and Settings say so |
| APNs not configured | Remote push shows "Not configured"; local alerts unaffected |
| App deleted / free provisioning expired (7 days) | No reminders at all; reinstall and sync |

## Words the app is allowed to use
| Evidence | Label |
|---|---|
| Reminder planned on the server | "Scheduled" |
| iOS listed the request as pending + receipt stored | "scheduled on this iPhone" |
| Reminder time passed, no action | "Not acknowledged" (never "ignored", never "delivered") |
| Owner pressed Acknowledge | "Acknowledged" (task stays open) |
| Action stored on the phone, not yet on the server | "pending sync" |
| Test notification accepted by iOS | "iOS accepted it; whether it shows depends on Focus/settings" |

## Health
- `GET /health/worker` (monitor token or bearer): `reminders.status` = `ready | degraded | unhealthy`
  with `reasons` such as `scheduler_stalled`, `worker_stalled`, `queue_lag`, `expired_leases`,
  `dead_letters`. Scheduler and worker are judged separately; `/health/live` says nothing about them.
- `GET /v1/notifications/status` (app): this device's permission, last receipt, applied vs current
  revision, `coverage` (`local_iphone` only with a fresh in-sync receipt, else `none_verified`).
- Reason codes in logs: `fired_local_channel_only`, `obsolete_task_closed`,
  `obsolete_parent_handled`, `skipped_<state>`; interactions log `outcome`/`reason`.

## Operations
- Change defaults: Settings › Notifications (re-plans open tasks) or `PATCH /v1/settings/notifications`.
- Edit a template: `PATCH /v1/reminder-policies/{slug}` with `If-Match`.
- Phone shows "Not synced in the last day": open the app with the server reachable, or pull to refresh.
- Dead reminder jobs: inspect `dead_letters`; a reminder whose job died still exists on the phone if it
  was synced before.
