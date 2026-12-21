# API v1 (Gate A)

All responses: `{"data": …, "meta": {"trace_id": "…", "next_cursor": …}}`.
Errors: `{"error": {"code", "message", "retryable", "details"}, "meta": {"trace_id"}}`.
`X-Request-ID` is accepted/echoed. Owner routes need `Authorization: Bearer <access_token>`.
OpenAPI at `/docs` in development (disabled in production).

| Method | Path | Notes |
|---|---|---|
| GET | `/health/live` | process only |
| GET | `/health/ready` | DB + migrations; 503 when not ready |
| GET | `/health/worker` | `X-Monitor-Token` or bearer; 503 when scheduler/worker stale |
| POST | `/v1/auth/pair/start` | `{platform, device_name}` → `{challenge_id, expires_at}` |
| POST | `/v1/auth/pair/complete` | `{challenge_id, code}` → 201 tokens; 401 `pairing_failed`; 429 |
| POST | `/v1/auth/refresh` | `{refresh_token}` → new pair; 401 `refresh_reuse` revokes family |
| POST | `/v1/auth/logout` | revokes the session family |
| GET | `/v1/me` | profile, home zone, authorised domains |
| GET | `/v1/devices` | enrolled devices |
| DELETE | `/v1/devices/{id}` | revoke device and all its sessions |
| POST | `/v1/tasks` | **Idempotency-Key required**; body below |
| GET | `/v1/tasks?view=today\|upcoming\|open\|all\|completed&domain=&limit=&cursor=` | |
| GET | `/v1/tasks/{id}` | + `history`, `reminders`; `ETag: "<version>"` |
| PATCH | `/v1/tasks/{id}` | **If-Match required** (428 if missing, 409 + current on stale) |
| POST | `/v1/tasks/{id}/complete` | If-Match; cancels pending reminders |
| POST | `/v1/tasks/{id}/reopen` | If-Match; `{reason}` |
| POST | `/v1/chat/messages` | `{client_message_id, body, security_domain}`; idempotent on client id |
| GET | `/v1/chat/messages?after_seq=&before_seq=&limit=` | `next_cursor` = last `seq` |
| POST | `/v1/chat/proposals/{message_id}/confirm` | runs the trusted tool |
| POST | `/v1/chat/proposals/{message_id}/dismiss` | |
| GET | `/v1/integrations` | always `connected: false` in Gate A |
| GET | `/v1/notifications/status` | `server_push: not_configured`, `delivery_sink: mock_sink` |

### Task body
```json
{"title": "Complete problem set", "priority": 3, "security_domain": "university",
 "due": {"kind": "datetime", "at": "2027-01-08T18:00:00-08:00", "timezone": "America/Los_Angeles"}}
```
`due.kind`: `none`; `date` with `on: "YYYY-MM-DD"` and optional `timezone` (omitted = floating);
`datetime` with `at` + IANA `timezone` (required). A wall-clock `at` without offset is resolved in
`timezone`; DST gaps → 422 `nonexistent_local_time`, overlaps → 422 `ambiguous_local_time`.

### Idempotency
Mutations accept `Idempotency-Key` (required on `POST /v1/tasks`; chat uses the client message id).
Same key + same body → original response with `Idempotent-Replayed: true`. Same key + different
body → 409 `idempotency_key_reused`. Keys are scoped per device and route.

## Gate B1 additions
| Method | Path | Notes |
|---|---|---|
| GET | `/v1/chat/conversations?limit=&cursor=&include_archived=` | owner/domain scoped, newest first |
| POST | `/v1/chat/conversations` | `{title?, security_domain}` |
| GET / PATCH | `/v1/chat/conversations/{id}` | PATCH `{title?, archived?}`, optional `If-Match` |
| GET | `/v1/chat/conversations/{id}/messages?before_seq=&after_seq=&limit=` | messages with `status`, `run_id`, `attachments[]`, `sources[]` |
| POST | `/v1/chat/turns` | **Idempotency-Key required**; 202 receipt; see chat_stream_protocol.md |
| GET | `/v1/chat/runs/{id}` | authoritative state, text, usage, error |
| GET | `/v1/chat/runs/{id}/events?after=` | SSE; `Last-Event-ID` supported |
| POST | `/v1/chat/runs/{id}/cancel` | idempotent |
| POST | `/v1/artifacts/uploads?filename=&security_domain=` | raw body = file bytes; **Idempotency-Key required**; optional `X-Content-SHA256`; 201 new / 200 deduplicated |
| GET | `/v1/artifacts/{id}` | metadata, processing state, transcription |
| GET | `/v1/artifacts/{id}/content` | authenticated download (`attachment`, `nosniff`, `no-store`) |
| DELETE | `/v1/artifacts/{id}` | only if not attached to a message (409 `artifact_in_use`) |
| POST | `/v1/audio/transcriptions` | `{artifact_id}` → job (reuses an existing job for the same audio) |
| GET | `/v1/audio/transcriptions/{id}` | state, text, `is_mock`, error |
| GET | `/v1/ai/status` | provider, lanes, features, budget — never keys |
| GET | `/v1/ai/usage?period=current_month` | spend/reservations vs caps, breakdown, estimate note |

New error codes: `provider_not_configured` (503), `model_capability_unsupported` (422),
`budget_exhausted` (402), `too_many_active_runs` (429), `unsupported_media` (415), `media_rejected`
/`file_too_large`/`corrupt_media`/`pdf_encrypted`/`checksum_mismatch` (422), `attachment_processing` (422),
`artifact_in_use` (409), `transcription_not_configured` (503).
`POST /v1/chat/messages` (Gate A) still works: it becomes a turn in your most recent conversation.

## Gate B2 additions (Prompt 3) — tasks, reminders, notifications, briefing

Prompt 3's suggested route names map onto existing routes where those already existed:
`POST /v1/task-proposals/{id}/confirm|reject` = existing `POST /v1/chat/proposals/{message_id}/confirm|dismiss`
(proposals live on assistant messages). Error codes keep the existing lowercase style
(`version_conflict`, `idempotency_key_reused`, `nonexistent_local_time`, `ambiguous_local_time`,
`invalid_timezone`, `already_completed`, `invalid_snooze`, `invalid_due_date`,
`unknown_reminder_policy`, `feature_not_available`, `invalid_schedule_revision`).

| Method | Path | Notes |
|---|---|---|
| GET | `/v1/tasks?view=…\|waiting&state=&priority=&due_from=&due_to=` | `priority` = minimum; date window in the owner's zone; each item has `reminder_summary` |
| POST/PATCH | `/v1/tasks…` | new optional fields: `priority` as label (`low`,`normal`,`high`,`critical_user_label`) or 0–4; `reminder_policy`; `remind_at` (manual reminder, needs offset); `notifications_muted`; `due_source_text`; `due.kind` accepts `date_only` |
| GET | `/v1/tasks/{id}/history` | append-only events |
| GET | `/v1/tasks/{id}/reminders` | all instances incl. superseded (history) |
| GET | `/v1/reminders?state=&before=&after=&limit=` | domain-scoped |
| POST | `/v1/reminders/{id}/acknowledge` | `{client_event_id, base_task_version?, client_observed_at?}` → `{outcome: applied\|noop\|stale, reason, …}`; never completes the task |
| POST | `/v1/reminders/{id}/snooze` | + `duration_minutes` (1–1440) → one new `snooze` instance; `task_due_changed: false` |
| POST | `/v1/reminders/preview` | `{due, priority, reminder_policy?, remind_at?}` → exact instants + skipped offsets; saves nothing |
| GET | `/v1/reminder-policies` | templates with offsets |
| PATCH | `/v1/reminder-policies/{slug}` | If-Match; re-plans tasks using it |
| GET/PATCH | `/v1/settings/notifications` | defaults, quiet hours, redaction, escalation; If-Match; PATCH re-plans open tasks |
| GET | `/v1/notifications/schedule?horizon_days=` | device schedule (see below) |
| POST | `/v1/notifications/client-receipts` | device report; idempotent on `client_event_id` |
| GET | `/v1/notifications/status` | this device + reminder service + `coverage` |
| GET | `/v1/briefings/today?date=YYYY-MM-DD` | deterministic dashboard data |

Interaction outcomes are typed results with HTTP 200 (`stale` when the reminder was superseded or
the task completed meanwhile, `noop` when already acknowledged/snoozed). Reusing a
`client_event_id` for a different action → 409 `idempotency_key_reused`.

### Schedule item
```json
{"reminder_id": "…", "task_id": "…", "task_version": 3, "request_id": "della.rem.<reminder_id>",
 "fire_at": "2027-01-08T23:00:00Z", "kind": "deadline_offset", "parent_reminder_id": null,
 "priority": 3, "priority_label": "high", "display_title": "Della reminder",
 "display_body": "Open Della to see details.", "redact_on_lock_screen": true,
 "action_category": "DELLA_REMINDER", "thread_id": "della.task.<task_id>"}
```
Envelope fields: `schedule_revision`, `generated_at`, `server_now`, `expires_at` (24 h),
`counts.{pending_in_horizon, pending_beyond_horizon, selected_for_device, omitted_by_cap}`,
`client_policy.{max_pending, high_priority_reserve, reconcile_on_foreground, stale_after_seconds}`.

### Client receipt
```json
{"client_event_id": "…", "schedule_revision": 27, "permission": "authorized",
 "observed_at": "2027-01-08T12:00:04Z", "timezone": "Asia/Kolkata",
 "scheduled": ["della.rem.…"], "failed": [{"request_id": "della.rem.…", "error_code": "ios_rejected"}],
 "pending_count": 8, "next_fire_at": "2027-01-08T15:00:00Z"}
```
`device_id` is optional and must equal the authenticated device (else 404). Ids that are not the
caller's reminders are counted as `rejected` without detail.
